"""Budgeted composition of formal instances from a frozen template catalogue."""

from collections import Counter, defaultdict
from fractions import Fraction
from hashlib import sha256
import json
from random import Random

from . import allocate_quotas, catalogue_identity
from ..snapshot_identity import require_same
from ..configuration import ValidationBudget
from ..evaluation import evaluate
from ..evaluation.coverage import coverage
from ..templates.catalogue import TemplateCatalogue, generate_template_catalogue
from ..templates.role_assignment import RoleConfig
from ..templates.instantiation import InstantiationConfig, instantiate_template
from ..templates.model import Template
from ..validation import Matcher

VERSION = "0.1.0"


def fingerprint(document):
    return sha256(json.dumps(document, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def configuration(document):
    """Normalize a portable configuration payload and validate its units."""
    if document.get("schema_version") != VERSION:
        raise ValueError("Unsupported capacity composer configuration version")
    required = {"schema_version", "target", "family_weights", "policy", "seed", "budget"}
    if set(document) != required or document["policy"] not in ("unguided", "deficit"):
        raise ValueError("Invalid capacity composer configuration fields or policy")
    if type(document["seed"]) is not int:
        raise ValueError("Seed must be an integer")
    try:
        weights = {name: str(Fraction(str(value))) for name, value in document["family_weights"].items()}
    except (ValueError, ZeroDivisionError) as error:
        raise ValueError("Family weights must be rational numbers") from error
    if not weights or any(not name or Fraction(weight) < 0 for name, weight in weights.items()):
        raise ValueError("Family weights must be nonnegative and name at least one family")
    if not any(Fraction(weight) for weight in weights.values()):
        raise ValueError("At least one family weight must be positive")
    allocate_quotas({key: Fraction(value) for key, value in weights.items()}, document["target"])
    budget = document["budget"]
    if set(budget) != {"templates", "tuples", "instances_per_template", "discovery_states",
                      "evidence_states", "evidence_bindings", "export_bytes"}:
        raise ValueError("Invalid exploration budget fields")
    if any(type(value) is not int or value < 0 for value in budget.values()):
        raise ValueError("Exploration budgets must be nonnegative integers")
    if any(not value for key, value in budget.items() if key not in ("templates", "export_bytes")):
        raise ValueError("Per-template budgets must be positive")
    return {**document, "family_weights": weights, "budget": dict(budget)}


def admission(row):
    if row["validation_status"] == "error":
        return "validation_error"
    if row["compilation_status"] != "supported":
        return "unsupported"
    profile = row["portability_status"]
    if profile["profile"] == "unknown":
        return "unresolved"
    if profile["profile"] != "eligible":
        return profile["reason"]
    if not row["answers"] or row["validation_status"] != "verified" or any(
        row["completeness_status"].get(field) != "exact"
        for field in ("answers", "evidence_search", "evidence_export", "sparql_replay")
    ):
        return "unresolved"
    return "pass"


def capacity_row(quota, observed, available, traversals):
    """Exactness refers only to the declared, frozen template scope."""
    tested = len(traversals)
    complete = available > 0 and tested == available and all(t["admission_complete"] for t in traversals)
    status = "exact" if complete else "lower_bound" if observed else "unknown"
    deficit = max(0, quota - observed)
    return {
        "requested": quota, "observed": observed, "status": status,
        "deficit_in_known_population": deficit,
        "confirmed_deficit_in_template_scope": deficit if complete else None,
        "additional_capacity": 0 if complete else None,
        "templates_available": available, "templates_traversed": tested,
        "exact_no_solution_traversals": sum(
            run.get("formal", {}).get("status") == "exact" and run["formal"]["value"] == 0
            for run in traversals),
        "exported_rejections": sum(
            count for run in traversals for label, count in run.get("admission", {}).items()
            if label not in ("pass", "duplicate", "unresolved", "validation_error")),
        "unresolved_exported_candidates": sum(
            run.get("admission", {}).get("unresolved", 0) + run.get("admission", {}).get("validation_error", 0)
            for run in traversals),
        "reason": "no_template_in_scope" if not available else "not_traversed" if not tested
        else "complete" if complete else "incomplete_traversal_or_admission",
    }



def prepare_templates(catalogue, selected, seed):
    """Bound orientation separately per selected family, preserving effective constraints."""
    rng = Random(seed)
    grouped = defaultdict(set)
    for record in catalogue.document["patterns"]:
        ids = record["identifiers"]
        if selected & {ids["structural_pattern_id"], ids["semantic_pattern_id"]}:
            grouped[record["topology"]["family"]].add(ids["semantic_pattern_id"])
    rules = RoleConfig(policy="ranked", max_patterns=8, max_assignments=4096,
                       max_per_pattern=4, max_parameters=3, max_templates=32)
    scope = generate_template_catalogue(catalogue, [], rules).document
    scope["family_runs"] = {}
    templates = {}
    for family, choices in sorted(grouped.items()):
        motifs = rng.sample(sorted(choices), min(len(choices), rules.max_patterns))
        doc = generate_template_catalogue(catalogue, motifs, rules).document
        scope["sources"].update(doc["sources"])
        for entry in doc["templates"]:
            templates.setdefault(entry["template"]["template_id"], entry)
        scope["family_runs"][family] = {"motifs": motifs, "statistics": doc["statistics"],
                                        "truncation": doc["truncation"]}
    scope["templates"] = list(templates.values())
    scope["statistics"] = {"selected": len(templates)}
    return TemplateCatalogue(scope)

def _scope(catalogue, templates):
    document = templates.document
    require_same(document, catalogue.document["kg"])
    if document["pattern_catalogue_sha256"] != catalogue_identity(catalogue):
        raise ValueError("Template catalogue does not match the motif catalogue")
    if document["graph_sha256"] != catalogue.document["kg"]["graph_sha256"]:
        raise ValueError("Template catalogue and motif catalogue use different graphs")
    topology = {p["identifiers"]["structural_pattern_id"]: p["identifiers"]["topology_id"]
                for p in catalogue.document["patterns"]}
    tasks = {}
    for entry in document["templates"]:
        template = entry["template"]
        source = document["sources"][entry["source"]]
        tasks[template["template_id"]] = (source["family"], template,
                                           (source["identifiers"]["directed_topology_id"]
                                            if "directed_topology_id" in source["identifiers"]
                                            else topology[source["identifiers"]["structural_pattern_id"]]))
    return tasks


def _priority(family, quotas, observations, attempts):
    deficit = max(0, quotas.get(family, 0) - observations[family])
    return (Fraction(deficit, (quotas.get(family, 0) or 1) * (1 + attempts[family])),
            -attempts[family])


def legacy_allocate(pool, quotas, target, rng):
    """Allocate legacy family quotas and fill the remaining slots from the reserve."""
    # First fulfill quotas, then fill remaining slots from the same seeded permutation.
    rng.shuffle(pool)
    kept, reserve, allocated = [], [], Counter()
    for row in pool:
        family = row["family"]
        if allocated[family] < quotas.get(family, 0):
            kept.append(row)
            allocated[family] += 1
        else:
            reserve.append(row)
    for row in reserve[:target - len(kept)]:
        kept.append(row)
        allocated[row["family"]] += 1
    return kept, allocated


def compose(kg, catalogue, templates, config, *, oracle=None, reference=None):
    """Explore, select and evaluate under one graph and one immutable template scope."""
    config = configuration(config)
    require_same(kg.metadata, catalogue.document["kg"], templates.document)
    graph = kg.metadata["graph_sha256"]
    if graph != catalogue.document["kg"]["graph_sha256"]:
        raise ValueError("Knowledge graph does not match the catalogue")
    tasks = _scope(catalogue, templates)
    weights = {key: Fraction(value) for key, value in config["family_weights"].items()}
    total = sum(weights.values())
    shares = {key: str(value / total) for key, value in weights.items()}
    quotas = allocate_quotas(weights, config["target"])
    rng = Random(config["seed"])
    order = sorted(tasks)
    rng.shuffle(order)
    remaining = dict.fromkeys(order)
    available = Counter(family for family, _, _ in tasks.values())
    admitted, observed, attempts, traversals = {}, Counter(), Counter(), []
    budget = config["budget"]
    bytes_left = budget["export_bytes"]
    matcher = Matcher(kg.graph) if remaining and budget["templates"] and bytes_left else None
    settings = InstantiationConfig(
        discovery=ValidationBudget(bindings=budget["tuples"], states=budget["discovery_states"]),
        evidence=ValidationBudget(bindings=budget["evidence_bindings"], states=budget["evidence_states"]),
        max_tuples=budget["tuples"], max_instances_per_template=budget["instances_per_template"],
        max_evidence_bindings=budget["evidence_bindings"], max_instances=budget["instances_per_template"],
        max_artifact_bytes=max(1, bytes_left), strategy="sample_distinct", seed=config["seed"],
    )
    while remaining and len(traversals) < budget["templates"] and bytes_left:
        identifier = (max(remaining, key=lambda key: _priority(tasks[key][0], quotas, observed, attempts))
                      if config["policy"] == "deficit" else next(iter(remaining)))
        del remaining[identifier]
        family, source, topology = tasks[identifier]
        run = instantiate_template(kg, Template.from_document(source), settings, matcher=matcher,
                                   byte_limit=bytes_left)
        bytes_left -= run["instance_payload_bytes"]
        attempts[family] += 1
        rows = run.pop("instances")
        states = Counter()
        for row in rows:
            decision = admission(row)
            if decision == "pass":
                if row["instance_id"] in admitted:
                    decision = "duplicate"
                else:
                    admitted[row["instance_id"]] = dict(row, family=family, topology_id=topology, eligible=True)
                    observed[family] += 1
            states[decision] += 1
        complete = (run["formal"]["status"] == "exact" and len(rows) == run["tuples_observed"]
                    and not (states["unresolved"] or states["validation_error"]))
        traversals.append(dict(run, family=family, instances_emitted=len(rows),
                               admission=dict(states), admission_complete=complete))
    families = sorted(weights.keys() | available.keys())
    by_family = defaultdict(list)
    for run in traversals:
        by_family[run["family"]].append(run)
    capacity = {family: capacity_row(quotas.get(family, 0), observed[family], available[family], by_family[family])
                for family in families}
    pool = [admitted[key] for key in sorted(admitted)]
    kept, allocated = legacy_allocate(pool, quotas, config["target"], rng)
    scope_id = fingerprint(templates.document)
    own = {"type": "eligible_population", "version": fingerprint(sorted(admitted)),
           "field": "template_id", "keys": sorted({row["template_id"] for row in pool})}
    if reference is None:
        counts = Counter(row["topology"]["family"] for row in catalogue.document["patterns"])
        if counts:
            reference = {"id": catalogue_identity(catalogue), "kind": "catalogue",
                         "shares": {key: str(Fraction(count, sum(counts.values()))) for key, count in counts.items()}}
    report = evaluate_composition(kg, kept, pool, traversals, shares, quotas, capacity, dict(allocated),
                                  oracle or {"version": scope_id, "field": "template_id", "type": "catalogue",
                                             "keys": sorted(tasks)}, reference)
    return {
        "schema_version": VERSION, "configuration": config, "graph_fingerprint": graph,
        "template_scope_sha256": scope_id, "capacity_scope": "frozen_template_catalogue",
        "capacity": capacity, "traversals": traversals, "pool": sorted(pool, key=lambda row: row["instance_id"]),
        "selected_ids": sorted(row["instance_id"] for row in kept), "budget_remaining": {
            "templates": budget["templates"] - len(traversals), "export_bytes": bytes_left},
        "coverage_own": coverage(kept, own), "admitted_distribution": dict(observed), "evaluation": report,
    }


def evaluate_composition(kg, selected, pool, traversals, shares, quotas, capacity, allocated, oracle, reference):
    dispositions = Counter({"pass": 0, "rejected": 0, "unresolved": 0})
    for run in traversals:
        dispositions.update(run["admission"])
    stages = []
    if traversals:
        raw = sum(run["tuples_observed"] for run in traversals)
        by_instance_limit = sum(run["excluded_by_instance_limit"] for run in traversals)
        by_byte_limit = sum(run["excluded_by_byte_limit"] for run in traversals)
        stages.append({"stage": "retention", "unit": "observed raw tuple", "entered": raw,
                       "dispositions": {"pass": sum(dispositions.values()), "rejected": 0, "unresolved": 0,
                                        "instance_limit": by_instance_limit, "byte_limit": by_byte_limit}})
        stages.append({"stage": "admission", "unit": "exported candidate record",
                       "entered": sum(dispositions.values()), "dispositions": dict(dispositions)})
    stages.append({"stage": "selection", "unit": "eligible distinct instance", "entered": len(pool),
                   "dispositions": {"pass": len(selected), "rejected": 0, "unresolved": 0,
                                    "not_selected": len(pool) - len(selected)}})
    spec = {"field": "family", "target": shares, "requested_quotas": quotas, "allocated": allocated,
            "capacity_by_stratum": {key: {"status": value["status"], "value": value["observed"]}
                                    for key, value in capacity.items()}}
    if reference is not None:
        spec["reference"] = reference
    return evaluate(kg, selected, annotations={"oracle": oracle, "distribution": spec,
                                               "eligibility_field": "eligible", "stages": stages},
                    capacities=traversals)

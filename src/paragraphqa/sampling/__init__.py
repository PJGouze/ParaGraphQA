"""Structural generation plans and bounded RDF sampling."""
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
from random import Random

from ..snapshot_identity import fields, require_same
from .. import ValidationBudget, __version__
from ..patterns.model import rdf_term
from ..validation import Matcher, guard_accepts, triple_order


STRATEGIES = ("uniform", "family-balanced", "catalogue-proportional", "support", "custom")
STRATA = ("family", "topology", "arcs", "variables", "predicates", "classes", "constraints",
          "loops", "parallel", "directed_cycle", "undirected_cycle")
MEASURES = ("distinct_bindings", "distinct_centers", "distinct_proofs")


def _json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _digest(value):
    return sha256(_json(value).encode()).hexdigest()


def catalogue_identity(catalogue):
    return _digest({k: ({a: b for a, b in v.items() if a not in {"source", "parse_warnings"}}
                        if k in {"kg", "ontology"} and v is not None else v)
                    for k, v in catalogue.document.items()})


def records(catalogue):
    return {r["identifiers"]["structural_pattern_id"]: r for r in catalogue.document["patterns"]}


def make_selection(catalogue, identifiers):
    selected = sorted(set(identifiers))
    if set(selected) - records(catalogue).keys():
        raise ValueError("Selection contains unknown structural identifiers")
    return {"schema_version": "0.2.0", "graph_sha256": catalogue.document["kg"]["graph_sha256"],
            "catalogue_sha256": catalogue_identity(catalogue),
            "engine_version": catalogue.document["components"]["enabling_kgrag"], "pattern_ids": selected}


def validate_selection(catalogue, selection):
    if not isinstance(selection, dict) or not isinstance(selection.get("pattern_ids"), list) or any(
        not isinstance(i, str) for i in selection["pattern_ids"]
    ):
        raise ValueError("Invalid pattern selection")
    identifiers = selection["pattern_ids"]
    current = make_selection(catalogue, [])
    version = selection.get("schema_version")
    fields = ["graph_sha256", "engine_version"]
    if version == "0.2.0" or "catalogue_sha256" in selection:
        fields.append("catalogue_sha256")
    if version not in {"0.1.0", "0.2.0"} or any(selection.get(k) != current[k] for k in fields):
        raise ValueError("Selection is incompatible with the catalogue or graph")
    if set(identifiers) - records(catalogue).keys():
        raise ValueError("Selection contains unknown structural identifiers")
    return current | {"pattern_ids": sorted(set(identifiers))}


def _cycle(edges, directed):
    adjacency = defaultdict(set)
    for left, right in edges:
        adjacency[left].add(right)
        if not directed:
            adjacency[right].add(left)
    seen, active = set(), set()

    def visit(node, parent):
        seen.add(node)
        active.add(node)
        for neighbor in adjacency[node]:
            if not directed and neighbor == parent:
                continue
            if neighbor in active or (neighbor not in seen and visit(neighbor, node)):
                return True
        active.remove(node)
        return False

    return any(visit(node, None) for node in list(adjacency) if node not in seen)


def structural_features(record):
    view = record["graph"]
    relations = [e for e in view["edges"] if e["kind"] == "relation"]
    pairs = [(e["source"], e["target"]) for e in relations]
    return {
        "family": record["topology"]["family"],
        "topology": record["identifiers"]["topology_id"],
        "arcs": len(relations),
        "variables": sum(n["term"]["kind"] == "variable" for n in view["nodes"]),
        "predicates": sorted({e["predicate"] for e in relations}),
        "classes": sorted({c for p in record["observed_profiles"].values() for c in p.get("observed_types", [])}),
        "constraints": _digest(record["effective_constraints"]),
        "loops": any(a == b for a, b in pairs),
        "parallel": len(pairs) != len(set(pairs)),
        "directed_cycle": _cycle(pairs, True),
        "undirected_cycle": _cycle(pairs, False),
    }


@dataclass(frozen=True)
class SamplingConfig:
    target: int = 1000
    strategy: str = "family-balanced"
    stratum: str = "family"
    seed: int = 42
    support_measure: str | None = None
    unavailable: str = "error"
    family_weights: dict = field(default_factory=dict)
    pattern_weights: dict = field(default_factory=dict)
    validation_budget: ValidationBudget = field(default_factory=ValidationBudget)
    sampling_budget: ValidationBudget = field(default_factory=ValidationBudget)
    sample_size: int = 10


def _weight(value):
    if type(value) not in (int, float):
        raise ValueError("Weights must be numbers")
    try:
        weight = Fraction(str(value))
    except ValueError as error:
        raise ValueError("Weights must be finite") from error
    if weight < 0:
        raise ValueError("Weights must be nonnegative")
    return weight


def allocate_quotas(weights, target):
    """Hamilton allocation with lexical identifier as the tie breaker."""
    if type(target) is not int or target < 0:
        raise ValueError("Target must be a nonnegative integer")
    weights = {key: (_weight(value) if not isinstance(value, Fraction) else value)
               for key, value in weights.items()}
    total = sum(weights.values())
    if any(value < 0 for value in weights.values()) or (target and not total):
        raise ValueError("Positive target requires positive total weight")
    shares = {key: weight * target / total if total else Fraction(0) for key, weight in weights.items()}
    quotas = {key: int(value) for key, value in shares.items()}
    order = sorted(shares, key=lambda key: (quotas[key] - shares[key], key))
    for key in order[:target - sum(quotas.values())]:
        quotas[key] += 1
    return quotas


def representative_root(record):
    """Choose a stable rooted identity for center counts."""
    return min((root["id"] for root in record["possible_roots"]), default=record["identifiers"].get("rooted_pattern_id"))


def _stratum_key(features, axis):
    value = features[axis]
    if axis in {"predicates", "classes"}:
        value = sorted("file-iri-sha256:" + _digest(iri) if iri.lower().startswith("file:") else iri
                       for iri in value)
    return value if isinstance(value, str) else _json(value)


def _support(record, measure, override):
    native = record["validation"]
    if override is None:
        if measure == "distinct_centers" and record["identifiers"].get("rooted_pattern_id") != representative_root(record):
            return None
        return native.get(measure) if native["support_status"] == "exact" else None
    return override.get("count") if override.get("status") == "exact" else None


def build_plan(catalogue, selection, config=None, support_observations=None):
    config = config or SamplingConfig()
    selection = validate_selection(catalogue, selection)
    if (config.strategy not in STRATEGIES or config.stratum not in STRATA or
            type(config.seed) is not int or type(config.sample_size) is not int or config.sample_size < 0 or
            config.unavailable not in {"error", "exclude"} or
            not isinstance(config.family_weights, dict) or not isinstance(config.pattern_weights, dict) or
            not isinstance(config.validation_budget, ValidationBudget) or
            not isinstance(config.sampling_budget, ValidationBudget)):
        raise ValueError("Invalid sampling configuration")
    ids = selection["pattern_ids"]
    by_id = records(catalogue)
    features = {i: structural_features(r) for i, r in by_id.items()}
    groups = defaultdict(list)
    families = defaultdict(list)
    for i in ids:
        groups[_stratum_key(features[i], config.stratum)].append(i)
        families[features[i]["family"]].append(i)
    weights = dict.fromkeys(ids, Fraction(1))
    if support_observations is not None and not isinstance(support_observations, dict):
        raise ValueError("Support observations must be keyed by structural motif ID")
    observations = support_observations or {}
    excluded = []
    if config.strategy == "family-balanced":
        weights = {i: Fraction(1, len(group)) for group in families.values() for i in group}
    if config.strategy == "support":
        if config.support_measure not in MEASURES or observations.keys() - set(ids):
            raise ValueError("Support weighting requires a single measure and selected observations")
        for i in ids:
            observation = observations.get(i)
            if observation is not None and (
                not isinstance(observation, dict) or
                set(observation) - {"measure", "status", "count", "root_id"} or
                {"measure", "status", "count"} - set(observation) or
                observation["measure"] != config.support_measure or
                observation.get("root_id") != (representative_root(by_id[i])
                                              if config.support_measure == "distinct_centers" else None) or
                (config.support_measure == "distinct_centers" and observation["status"] == "exact"
                 and not observation.get("root_id")) or
                observation["status"] not in {"exact", "partial", "unknown", "error"} or
                (observation["status"] == "exact") != (type(observation["count"]) is int) or
                (observation["count"] is not None and
                 (type(observation["count"]) is not int or observation["count"] < 0))
            ):
                raise ValueError("Invalid support observation")
            count = _support(by_id[i], config.support_measure, observation)
            if count is None:
                excluded.append(i)
            else:
                weights[i] = _weight(count)
        if excluded and config.unavailable == "error":
            raise ValueError(f"Exact comparable support unavailable for {len(excluded)} motifs")
        for i in excluded:
            weights[i] = Fraction(0)
    elif config.support_measure is not None or observations:
        raise ValueError("Support observations require support weighting")
    if config.strategy == "custom":
        if config.family_weights.keys() - families.keys() or config.pattern_weights.keys() - set(ids):
            raise ValueError("Custom weights reference an absent family or motif")
        for family, group in families.items():
            mass = _weight(config.family_weights.get(family, 1))
            relative = {i: _weight(config.pattern_weights.get(i, 1)) for i in group}
            total = sum(relative.values())
            weights.update({i: mass * relative[i] / total if total else Fraction(0) for i in group})
    elif config.family_weights or config.pattern_weights:
        raise ValueError("Custom weights require the custom strategy")
    group_weights = {k: sum(weights[i] for i in group) for k, group in groups.items()}
    # Family strategies allocate family totals first, independently of the reporting stratum.
    partition = families if config.strategy in {"family-balanced", "catalogue-proportional", "custom"} else groups
    totals = allocate_quotas({k: sum(weights[i] for i in group) for k, group in partition.items()}, config.target)
    quotas = {i: n for k, group in partition.items()
              for i, n in allocate_quotas({i: weights[i] for i in group}, totals[k]).items()}
    total = sum(group_weights.values())
    normalized = {i: str(weights[i] / total if total else Fraction(0)) for i in ids}
    distributions = {}
    for axis in dict.fromkeys(("family", "arcs", config.stratum)):
        population = Counter(_stratum_key(features[i], axis) for i in by_id)
        chosen = defaultdict(list)
        for i in ids:
            chosen[_stratum_key(features[i], axis)].append(i)
        distributions[axis] = {
            key: {"catalogue": n, "selected": len(chosen[key]),
                  "target_share": str(sum((Fraction(normalized[i]) for i in chosen[key]), Fraction(0))),
                  "allocated": sum(quotas[i] for i in chosen[key]), "generated": 0}
            for key, n in sorted(population.items())
        }
    return {"schema_version": "0.1.0", "engine_version": __version__, "selection": selection,
            "configuration": asdict(config), "support_observations": observations,
            "support_excluded": excluded, "normalized_weights": normalized, "quotas": quotas,
            "distributions": distributions, "templates": [], "truncation": {"sampling_performed": False},
            "feasibility": {"target": config.target, "allocated": sum(quotas.values()), "status": "unknown",
                            "known_capacity": None, "capacity_lower_bound": None, "feasible_quota": None,
                            "unfulfilled_quota": None, "generated": 0}}


def config_from_dict(document):
    config = dict(document)
    for key in ("validation_budget", "sampling_budget"):
        if key in config:
            config[key] = ValidationBudget(**config[key])
    return SamplingConfig(**config)


def validate_plan(catalogue, plan):
    try:
        expected = build_plan(catalogue, plan["selection"], config_from_dict(plan["configuration"]),
                              plan["support_observations"])
        if _json(plan) != _json(expected):
            raise ValueError("Plan contents differ from the reproducible allocation")
    except (TypeError, KeyError, AttributeError) as error:
        raise ValueError("Invalid generation plan") from error
    return expected


def save_plan(catalogue, plan, destination):
    Path(destination).write_text(_json(validate_plan(catalogue, plan)) + "\n", encoding="utf-8")


def load_plan(catalogue, source):
    return validate_plan(catalogue, json.loads(Path(source).read_text(encoding="utf-8")))


def sample_instantiations(kg, catalogue, identifier, config=None):
    """Sample unique complete bindings uniformly within the retained traversal prefix."""
    require_same(kg.metadata, catalogue.document["kg"])
    if kg.metadata["graph_sha256"] != catalogue.document["kg"]["graph_sha256"]:
        raise ValueError("RDF graph fingerprint differs from the catalogue")
    config = config or SamplingConfig()
    if (type(config.sample_size) is not int or config.sample_size < 0 or type(config.seed) is not int or
            not isinstance(config.sampling_budget, ValidationBudget)):
        raise ValueError("Invalid sample size, seed or sampling budget")
    pattern = catalogue.pattern(identifier)
    triples = tuple(sorted(set((*pattern.triples, *pattern.types)), key=triple_order))
    budget = config.sampling_budget
    matches = {}

    def collect(binding, proof):
        serialized = {str(v): rdf_term(t) for v, t in sorted(binding.items())}
        proof_rows = sorted(([rdf_term(term) for term in row] for row in proof), key=_json)
        binding_id = _digest(serialized)
        matches[binding_id] = {"binding_id": binding_id, "proof_id": _digest(proof_rows),
                               "binding": serialized, "proof": proof_rows}

    _, result = Matcher(kg.graph).count(
        triples, limit=budget.bindings, states=budget.states, seconds=budget.seconds, ordered=True,
        accept=lambda row: all(guard_accepts(g, row[g.variable]) for g in pattern.guards), collect=collect,
    )
    chosen = Random(config.seed).sample(sorted(matches), min(len(matches), config.sample_size))
    return {**fields(kg.metadata), "pattern_id": identifier, "graph_sha256": kg.metadata["graph_sha256"],
            "configuration": asdict(config), "population_examined": len(matches),
            "proofs_examined": len({row["proof_id"] for row in matches.values()}),
            "exhaustive": result["statut"] == "exhaustif", "termination": result["statut"],
            "stop_reason": result["stop_reason"], "states": result["etats"], "samples": [matches[key] for key in chosen]}

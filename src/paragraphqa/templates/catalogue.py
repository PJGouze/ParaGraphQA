"""Versioned, provenance-preserving catalogues of generated orientations."""
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace

from rdflib import RDF, URIRef, Variable
import gzip
import json
from pathlib import Path

from ..snapshot_identity import fields, require_same
from ..catalogue import graph_view, pattern_from_view
from ..patterns.model import decode_term, rdf_term
from ..validation import validate_witness
from ..semantic_profiles import profile_binding
from ..sampling import catalogue_identity
from .model import MULTIVARIABLE_VERSION, Template
from .role_assignment import RoleConfig, candidate_key, enumerate_orientations, orientation_counts

VERSION = "0.1.0"


@dataclass(frozen=True)
class TemplateCatalogue:
    document: dict

    def inspect(self, identifier):
        for entry in self.document["templates"]:
            if entry["template"]["template_id"] == identifier:
                return entry
        raise KeyError(identifier)

    def export(self, destination):
        path = Path(destination)
        data = (json.dumps(self.document, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                           allow_nan=False) + "\n").encode()
        path.write_bytes(gzip.compress(data, mtime=0) if path.suffix == ".gz" else data)

    @classmethod
    def load(cls, source):
        path = Path(source)
        raw = path.read_bytes()
        document = json.loads(gzip.decompress(raw) if path.suffix == ".gz" else raw)
        if not isinstance(document, dict) or document.get("schema_version") not in (VERSION, MULTIVARIABLE_VERSION):
            raise ValueError("Unsupported template catalogue version")
        for key in ("graph_sha256", "pattern_catalogue_sha256", "configuration", "statistics",
                    "truncation", "sources", "templates"):
            if key not in document:
                raise ValueError(f"Missing template catalogue field: {key}")
        options = dict(document["configuration"])
        typed = options.pop("witness_types", False)
        config = RoleConfig(**options)
        if type(typed) is not bool or (typed and not config.multivariable) or config.multivariable != (
            document["schema_version"] == MULTIVARIABLE_VERSION
        ):
            raise ValueError("Inconsistent template catalogue mode")
        identifiers = set()
        for entry in document["templates"]:
            Template.from_document(entry["template"])
            identifier = entry["template"]["template_id"]
            if identifier in identifiers or not entry["routes"] or any(
                    route["source"] not in document["sources"] for route in entry["routes"]):
                raise ValueError("Duplicate template or missing source route")
            identifiers.add(identifier)
        return cls(document)


def _typed_record(record, kg):
    """Offer one explicit class variant from the first verified source witness."""
    pattern = pattern_from_view(record["graph"])
    if pattern.types or not record["evidence"]:
        return None
    binding = {Variable(v): decode_term(t) for v, t in record["evidence"][0]["binding"].items()}
    triples = tuple(sorted({(v, RDF.type, cls) for v, term in binding.items()
                            for cls in kg.graph.objects(term, RDF.type) if isinstance(cls, URIRef)}))
    if not triples:
        return None
    typed = replace(pattern, types=triples)
    witness = validate_witness(kg, typed, binding)
    if witness["status"] != "verified":
        return None
    return {**record, "graph": graph_view(typed), "identifiers": typed.ids(),
            "evidence": [{"binding": record["evidence"][0]["binding"],
                          "triples": [list(map(rdf_term, row)) for row in witness["triples"]]}],
            "observed_profiles": profile_binding(kg.graph, binding),
            "validation": {"witness_status": "verified", "support_status": "unknown",
                           "bindings_lower_bound": 1},
            "provenance": [*record["provenance"], {"method": "explicit_types", "origin": "first_verified_witness"}]}


def generate_template_catalogue(catalogue, identifiers=None, config=None, *, raw=False, typing_kg=None):
    """Enumerate structural/semantic IDs in deterministic order, with cumulative budgets."""
    config = config or RoleConfig()
    selected_ids = set(identifiers) if identifiers is not None else None
    records = sorted(catalogue.document["patterns"], key=lambda row: (
        row["identifiers"]["structural_pattern_id"], row["identifiers"]["semantic_pattern_id"]))
    available = {record["identifiers"][key] for record in records
                 for key in ("structural_pattern_id", "semantic_pattern_id")}
    if selected_ids is not None and not selected_ids <= available:
        raise ValueError("Unknown pattern identifier in selection")
    records = [record for record in records if selected_ids is None or selected_ids & {
        record["identifiers"]["structural_pattern_id"], record["identifiers"]["semantic_pattern_id"]}]
    if typing_kg is not None:
        require_same(typing_kg.metadata, catalogue.document["kg"])
        if not config.multivariable or typing_kg.metadata["graph_sha256"] != catalogue.document["kg"]["graph_sha256"]:
            raise ValueError("Witness typing requires multivariable mode and the matching RDF snapshot")
        # Only inspect source records within the declared motif budget.
        variants = [_typed_record(record, typing_kg) for record in records[:config.max_patterns]]
        records = [item for index, row in enumerate(records)
                   for item in (row, variants[index] if index < len(variants) else None)
                   if item is not None]
    totals = Counter()
    decisions = Counter()
    canonical, compatible, policy_eligible = set(), set(), set()
    sources, finalists = {}, {}
    routes = defaultdict(list)
    source_occurrences = Counter()
    for record in records:
        ids = record["identifiers"]
        semantic_id = ids["semantic_pattern_id"]
        source_occurrences[semantic_id] += 1
        occurrence = source_occurrences[semantic_id]
        source = semantic_id if occurrence == 1 else f"{semantic_id}:{occurrence}"
        n = sum(node["term"]["kind"] == "variable" for node in record["graph"]["nodes"])
        theoretical, eligible = orientation_counts(n, config)
        totals["theoretical"] += theoretical
        totals["eligible"] += eligible
        if len(sources) >= config.max_patterns or totals["examined"] >= config.max_assignments:
            continue
        try:
            pattern = pattern_from_view(record["graph"])
            if config.multivariable:
                ids = {**ids, **pattern.topology_ids()}
            result = enumerate_orientations(
                pattern, config, evidence=record["evidence"], observed=record["observed_profiles"],
                support_status=record["validation"]["support_status"],
                type_provenance=(f"source:{source}",) * len(pattern.types),
                guard_provenance=(f"source:{source}",) * len(pattern.guards),
                assignment_budget=config.max_assignments - totals["examined"], raw=raw,
            )
        except ValueError as error:
            # Retain an explicit source diagnostic for constraints rejected by v0.1.
            result = {"profiles": {}, "statistics": {"examined": 0, "unexamined": eligible},
                      "family": record["topology"]["family"], "selected": [], "candidates": [], "raw": []}
            decisions["invalid_source"] += 1
            failure = str(error)
        else:
            failure = None
        stats = result["statistics"]
        for key in ("examined", "invalid", "duplicates"):
            totals[key] += stats.get(key, 0)
        sources[source] = {
            "identifiers": ids, "family": result["family"], "profiles": result["profiles"],
            "provenance": record["provenance"], "statistics": stats, "error": failure,
            "decisions": dict(Counter(c.decision for c in result["candidates"])),
        }
        if raw:
            sources[source]["raw"] = result["raw"]
        if raw or config.multivariable:
            sources[source]["candidates"] = [c.diagnostic() for c in result["candidates"]]
        for candidate in result["candidates"]:
            identifier = candidate.identifier
            canonical.add(identifier)
            decisions[candidate.decision] += 1
            if candidate.compilation == "supported":
                compatible.add(identifier)
            if candidate.decision in {"selected", "per_pattern_limit"}:
                policy_eligible.add(identifier)
            routes[identifier].append({"source": source, **candidate.diagnostic()})
        for candidate in result["selected"]:
            old = finalists.get(candidate.identifier)
            if old is None or candidate_key(candidate) < candidate_key(old[0]):
                finalists[candidate.identifier] = (candidate, source)
    ordered = sorted(finalists.values(), key=lambda pair: candidate_key(pair[0]))
    entries = []
    for item, source in ordered[:config.max_templates]:
        document = item.template.to_document()
        document["provenance"] = {"assignment": "automatic", "representative_source": source}
        entries.append({"template": document, "source": source, "portability": item.portability,
                        "ranking": item.ranking, "routes": routes[item.identifier]})
    if config.multivariable:
        exported = {entry["template"]["template_id"] for entry in entries}
        for source in sources.values():
            for candidate in source["candidates"]:
                candidate["catalogue_status"] = ("exported" if candidate["template_id"] in exported else
                                                 "catalogue_limit" if candidate["decision"] == "selected" else
                                                 candidate["decision"])
    totals.update(patterns_requested=len(records), patterns_processed=len(sources),
                  patterns_unprocessed=len(records) - len(sources), canonical=len(canonical),
                  canonical_duplicates=totals["examined"] - totals["invalid"] - len(canonical),
                  compatible=len(compatible), policy_eligible=len(policy_eligible), selected=len(entries),
                  after_per_pattern_limits=len(finalists))
    truncation = {
        "motif_limit": len(sources) >= config.max_patterns and len(sources) < len(records),
        "assignment_limit": totals["examined"] >= config.max_assignments and totals["examined"] < totals["eligible"],
        "unexamined_eligible": totals["eligible"] - totals["examined"],
        "per_pattern_limit": decisions["per_pattern_limit"],
        "catalogue_limit": len(finalists) - len(entries),
    }
    configuration = asdict(config)
    if not config.multivariable:
        configuration.pop("multivariable")
    elif typing_kg is not None:
        configuration["witness_types"] = True
    return TemplateCatalogue({
        "schema_version": MULTIVARIABLE_VERSION if config.multivariable else VERSION,
        **fields(catalogue.document["kg"]),
        "graph_sha256": catalogue.document["kg"]["graph_sha256"],
        "pattern_catalogue_sha256": catalogue_identity(catalogue),
        "configuration": configuration, "statistics": dict(totals) | {"decisions_by_source": dict(decisions)},
        "truncation": truncation, "sources": sources, "templates": entries,
    })

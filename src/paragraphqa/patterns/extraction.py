"""Merge the independently observed stars and composed RDF patterns."""
from collections import Counter
from dataclasses import asdict

from rdflib import Variable

from .canonicalization import canonical
from .characteristic_sets import Index, enumerate_stars
from .composition import discover
from .model import Pattern, classify, rdf_term
from ..catalogue import Catalogue, graph_view
from ..configuration import ExtractionConfig
from ..semantic_profiles import profile_binding
from ..validation import Matcher, validate_witness, witness_binding


def extract_patterns(kg, config=None, *, semantic_profile=None):
    """Discover structural motifs. Optional semantic metadata never changes discovery."""
    config = config or ExtractionConfig()
    index = Index(kg.graph)
    records = {}
    truncation = {}
    rejected = Counter()
    sig_counts = {}

    def insert(pattern, binding, method, origin, center_count=None, lower_bound=None):
        mapping_status = validate_witness(kg, pattern, binding)
        if mapping_status["status"] != "verified":
            rejected["invalid_witness"] += 1
            return
        record = records.get(pattern.triples)
        if record is None:
            ids = Pattern(pattern.triples, pattern.types, pattern.guards).ids()
            abstract = Pattern(pattern.triples, pattern.types, pattern.guards)
            record = records[pattern.triples] = {
                "identifiers": ids, "graph": graph_view(abstract), "topology": classify(pattern.triples),
                "provenance": [], "possible_roots": [], "effective_constraints": {"types": [], "guards": []},
                "observed_profiles": profile_binding(kg.graph, binding),
                "validation": {"witness_status": "verified", "support_status": "unknown",
                               "distinct_bindings": None, "distinct_proofs": None, "images_by_variable": None,
                               "injective_mni": None, "distinct_centers": None, "budget_exceeded": False,
                               "bindings_lower_bound": lower_bound or 1},
                "evidence": [{"binding": {str(v): rdf_term(t) for v, t in sorted(binding.items())},
                              "triples": [[rdf_term(t) for t in row] for row in mapping_status["triples"]]}],
                "question_roles": {"parameters": [], "answers": [], "template_status": "reserved"},
            }
        if lower_bound is not None:
            record["validation"]["bindings_lower_bound"] = max(record["validation"]["bindings_lower_bound"], lower_bound)
        provenance = {"method": method, "origin": origin}
        if provenance not in record["provenance"]:
            record["provenance"].append(provenance)
        if pattern.root is not None:
            signature = canonical(pattern.triples, pattern.root)
            root_entry = next((r for r in record["possible_roots"] if r["signature"] == signature), None)
            if root_entry is None:
                nodes = sorted({v for row in pattern.triples for v in row if isinstance(v, Variable)
                                and canonical(pattern.triples, v) == signature})
                root_entry = {"signature": signature, "id": pattern.ids()["rooted_pattern_id"],
                              "node_ids": [f"variable:{v}" for v in nodes], "distinct_centers": center_count}
                record["possible_roots"].append(root_entry)
            elif root_entry["distinct_centers"] != center_count:
                raise ValueError("Conflicting support for equivalent rooted patterns")

    variants = ("classique", "sans-types") if config.include_classic else ("sans-types",)
    for variant in variants if config.characteristic_sets else ():
        groups = index.groups(variant)
        sig_counts[variant] = len(groups)
        candidates, caps = enumerate_stars(groups, per_signature=config.per_signature_width,
                                          per_width=config.per_star_width, seed=config.seed,
                                          max_width=min(config.max_arcs, config.star_width, config.max_variables - 1))
        truncation[variant] = {str(width): limits for width, limits in caps.items()}
        for arcs in candidates:
            postings = [index.postings[e] for e in arcs]
            centers = set.intersection(*postings)
            if len(centers) < config.min_support:
                rejected["below_min_support"] += 1
                continue
            center = min(centers)
            root = Variable("centre")
            binding = {root: center}
            rows = []
            for i, (direction, predicate) in enumerate(arcs):
                end = Variable(f"edge{i}")
                binding[end] = min(index.edges[center][direction, predicate])
                rows.append((root, predicate, end) if direction == "out" else (end, predicate, root))
            (triples, _, _), renaming = canonical(rows, with_mapping=True)
            normalized = {renaming[v]: t for v, t in binding.items()}
            insert(Pattern(triples, root=renaming[root]), normalized, "characteristic_sets",
                   "classic_outgoing" if variant == "classique" else "oriented", len(centers))

    if config.composition:
        candidates, stats = discover(index, max_edges=config.max_arcs, max_vars=config.max_variables,
                                     degree=config.max_degree, centers_cap=config.max_centers,
                                     per_family=config.per_composition_family, cycle_multiplier=config.cycle_multiplier,
                                     seconds=config.discovery_seconds, operations=config.discovery_operations, seed=config.seed)
        truncation["composition"] = {k: v for k, v in stats.items() if k != "secondes"}
        matcher = Matcher(kg.graph) if config.min_support > 1 else None
        for triples, (example, origin, _) in sorted(candidates.items()):
            lower = None
            if matcher is not None:
                _, comparison = matcher.count(triples, limit=config.min_support, states=config.validation.states,
                                              seconds=config.validation.seconds, ordered=config.validation.seconds is None)
                lower = comparison["liaisons_explorees_borne_inferieure"]
                if lower < config.min_support:
                    rejected["below_min_support" if comparison["statut"] == "exhaustif"
                             else "min_support_unverified_under_budget"] += 1
                    continue
            binding = witness_binding(triples, example)
            if binding is None:
                rejected["invalid_witness"] += 1
                continue
            insert(Pattern(triples), binding, "composition", origin, lower_bound=lower)

    for record in records.values():
        for root in record["possible_roots"]:
            root.pop("signature")
    from rdflib import __version__ as rdflib_version
    from .. import __version__

    return Catalogue({
        "schema_version": "0.1.0", "kg": kg.metadata, "ontology": kg.ontology.metadata if kg.ontology else None,
        "components": {"enabling_kgrag": __version__, "rdflib": rdflib_version,
                       "characteristic_sets": "09-B", "composition": "09-C", "evidence": "05"},
        "configuration": asdict(config),
        "statistics": {"patterns": len(records), "signatures": sig_counts, "rejected": dict(rejected),
                       "topologies": dict(Counter(r["topology"]["family"] for r in records.values()))},
        "limits": {"truncation": truncation, "global_support_measured_automatically": False,
                   "min_support_definition": "centers for stars, distinct bindings for composition"},
        "semantic_annotations": semantic_profile,
        "patterns": sorted(records.values(), key=lambda r: r["identifiers"]["structural_pattern_id"]),
    })

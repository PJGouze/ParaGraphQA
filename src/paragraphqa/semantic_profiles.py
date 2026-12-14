"""Explicit RDF observations and a read-only adapter for optional sheXer exports."""
from collections import Counter
from rdflib import Literal
from rdflib.namespace import RDF, SH

from .ingestion import LEXICAL, load_kg
from .patterns.model import rdf_term


def profile_binding(graph, binding):
    return {str(var): {
        "term": rdf_term(node),
        "observed_types": sorted(map(str, graph.objects(node, RDF.type))),
        "labels": [rdf_term(t) for t in sorted({o for p, o in graph.predicate_objects(node)
                                               if p in LEXICAL and isinstance(o, Literal)})],
        "outgoing_cardinalities": dict(sorted(Counter(str(p) for p in graph.predicates(node)).items())),
    } for var, node in sorted(binding.items())}


def shexer_shacl_profile(source):
    """Load annotations from a separately exported SHACL file. No constraint promotion."""
    graph = load_kg(source, format="turtle").graph
    shapes = []
    for shape in sorted(set(graph.subjects(RDF.type, SH.NodeShape))):
        paths = []
        for prop in sorted(graph.objects(shape, SH.property)):
            paths.append({str(p): [rdf_term(o) for o in sorted(graph.objects(prop, p))]
                          for p in sorted(set(graph.predicates(prop)))})
        shapes.append({"shape": rdf_term(shape), "target_classes": sorted(map(str, graph.objects(shape, SH.targetClass))),
                       "constraints_as_observations": paths})
    return {"method": "shexer-export", "shapes": shapes}

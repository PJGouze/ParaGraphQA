"""Formal query inspection on the local conjunctive fragment."""

from collections import Counter
from functools import lru_cache
from hashlib import sha256

from pyparsing import ParseBaseException
from rdflib import RDF, URIRef, Variable
from rdflib.plugins.sparql import prepareQuery

from ..evidence.reconstruction import FragmentNonPrisEnCharge, motifs
from ..patterns.canonicalization import canonical


@lru_cache(maxsize=256)
def contract(source, *, distinct=False):
    root = prepareQuery(source).algebra
    projection = root.p.p if distinct and root.p.name == "Distinct" else root.p
    if root.name != "SelectQuery" or root.datasetClause or projection.name != "Project":
        raise FragmentNonPrisEnCharge("Expected simple local SELECT")
    tables = []
    triples = motifs(projection.p, tables)
    if not triples:
        raise FragmentNonPrisEnCharge("Expected a nonempty BGP")
    return triples, tables, projection.PV


def inspect(row):
    if not row.get("answer_query"):
        return None
    try:
        triples, tables, projection = contract(row["answer_query"], distinct="answer_variables" in row)
    except (FragmentNonPrisEnCharge, ParseBaseException):
        return None
    relations = [p for _, p, _ in triples if p != RDF.type]
    return {
        "relation_edges": len(relations),
        "triple_patterns": len(triples),
        "type_constraints": sum(p == RDF.type for _, p, _ in triples),
        "local_rooted_shape": local_shape(triples, projection, tables),
        "operators": ["SELECT", "BGP"] + (["VALUES"] if tables else []),
        "relations": sorted({str(p) for p in relations if isinstance(p, URIRef)}),
        "classes": sorted({str(o) for _, p, o in triples if p == RDF.type and isinstance(o, URIRef)}),
        "schema_complete": all(isinstance(p, URIRef) and (p != RDF.type or isinstance(o, URIRef))
                               for _, p, o in triples),
    }


def local_shape(triples, projection, tables):
    """Local adaptation retaining direction, root, type edges and input positions."""
    vertices = {term for s, _, o in triples for term in (s, o)}
    if len(projection) != 1 or projection[0] not in vertices or len(vertices) > 8:
        return None
    if any(not isinstance(p, URIRef) for _, p, _ in triples):
        return None
    nodes = {term: Variable(str(index)) for index, term in enumerate(sorted(vertices, key=lambda t: t.n3()))}
    inputs = {term for table in tables for binding in table for term in binding}
    colors = [(nodes[term], "input" if term in inputs else "variable" if isinstance(term, Variable)
               else "constant") for term in vertices]
    counts = Counter((s, p == RDF.type, o) for s, p, o in set(triples))
    arcs = [(nodes[s], URIRef(f"urn:shape:{'type' if typed else 'relation'}:{count}"), nodes[o])
            for (s, typed, o), count in counts.items()]
    shape = canonical(arcs, root=nodes[projection[0]], guards=colors)
    return sha256(repr(shape).encode()).hexdigest()

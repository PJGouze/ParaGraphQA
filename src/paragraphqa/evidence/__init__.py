"""Proof reconstruction and an independent RDFLib SPARQL check."""
import json

from rdflib import URIRef, Variable

from .reconstruction import reconstruire
from ..validation import guard_accepts, query


def pattern_query(pattern):
    source = query((*pattern.triples, *pattern.types))
    filters = []
    for g in pattern.guards:
        var = g.variable.n3()
        if g.kind == "datatype":
            expr = f"DATATYPE({var}) = {URIRef(g.value).n3()}"
        elif g.kind == "language":
            expr = f"LCASE(LANG({var})) = {json.dumps(g.value.lower())}"
        else:
            expr = f"{ {'iri': 'isIRI', 'blank': 'isBlank', 'literal': 'isLiteral'}[g.kind]}({var})"
        filters.append(f"  FILTER ({expr})\n")
    return source[:-2] + "".join(filters) + "}\n"


def reconstruct_proofs(kg, pattern, *, max_bindings=100, budget=None):
    """Use the historical engine only after unguarded BGP preflight."""
    from ..configuration import ValidationBudget
    from ..validation import recompute_support
    from ..patterns.model import Pattern

    preflight = recompute_support(kg, Pattern(pattern.triples, pattern.types), budget or ValidationBudget(bindings=max_bindings))
    if preflight["status"] != "exact" or preflight["distinct_bindings"] > max_bindings:
        return {"status": "budget_exceeded", "solutions": None}
    triples = tuple(sorted(set((*pattern.triples, *pattern.types))))
    if not any(isinstance(term, Variable) for triple in triples for term in triple):
        return {"status": "exact", "solutions": [({}, triples)] if preflight["distinct_bindings"] else []}
    record = reconstruire(kg.graph, query(triples))
    return {"status": "exact", "solutions": [(row, proof) for row, proof in record["solutions"]
            if all(guard_accepts(g, row[g.variable]) for g in pattern.guards)]}


def verify_sparql(kg, pattern, *, budget=None):
    """Cross-check bounded BGP results with RDFLib SPARQL."""
    from collections import Counter
    from ..validation import recompute_support

    measured = recompute_support(kg, pattern, budget)
    if measured["status"] != "exact":
        return {"status": "unknown", "binding_count": None}
    native = reconstruct_proofs(kg, pattern, budget=budget)
    if native["status"] != "exact":
        return {"status": "unknown", "binding_count": None}
    target = Counter(frozenset((str(k), v) for k, v in row.items()) for row, _ in native["solutions"])
    source = pattern_query(pattern)
    if not any(isinstance(term, Variable) for row in (*pattern.triples, *pattern.types) for term in row):
        observed = Counter([frozenset()]) if bool(kg.graph.query(source.replace("SELECT *", "ASK", 1))) else Counter()
    else:
        observed = Counter(frozenset((str(k), v) for k, v in row.asdict().items())
                           for row in kg.graph.query(source))
    count = sum(observed.values())
    return {"status": "verified" if target == observed and count == measured["distinct_bindings"]
            else "mismatch", "binding_count": count}

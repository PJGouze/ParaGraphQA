"""Role-aware identity for bounded RDF motifs."""
from collections import Counter

from rdflib import Variable

from ..patterns.canonicalization import canonical
from ..patterns.model import _hash, rdf_term
from .model import guard_key


def _canonical(template):
    colors = [(v, f"role:{role}") for role, variables in (
        ("answer", template.answer_variables), ("parameter", template.parameter_variables),
        ("existential", template.existential_variables),
    ) for v in variables]
    colors.extend((v, f"guard:{kind}:{value}") for v, kind, value in map(guard_key, template.guards))
    return canonical(template.triples, guards=colors, with_mapping=True, lexical_tiebreak=True)


def template_identity(template):
    key, _ = _canonical(template)
    return _hash("tpl-v2" if template.multivariable else "tpl", key)


def semantic_obligations(template):
    """Return stable canonical references with no linguistic interpretation."""
    key, names = _canonical(template)
    triples = key[0]
    types = {tuple(names.get(term, term) for term in row) for row in template.pattern.types}
    prefix = template.template_id
    obligations = []

    def add(kind, payload):
        obligations.append({"id": _hash("obl", (prefix, kind, payload)), "kind": kind, "value": payload})

    def order(terms):
        return sorted(terms, key=lambda term: term.n3())

    for kind, variables in (("answer", template.answer_variables), ("parameter", template.parameter_variables)):
        for variable in order(names[v] for v in variables):
            add(kind, rdf_term(variable))
    for row in triples:
        add("type" if row in types else "relation", [rdf_term(term) for term in row])
    for term in order({t for row in triples for t in row if not isinstance(t, Variable)}):
        add("constant", rdf_term(term))
    counts = Counter(t for row in triples for t in row if isinstance(t, Variable))
    for term in order(v for v, count in counts.items() if count > 1):
        add("shared_variable", {"variable": str(term), "occurrences": counts[term]})
    for variable, kind, value in sorted((names[v], k, s) for v, k, s in map(guard_key, template.guards)):
        add("guard", {"variable": str(variable), "kind": kind, "value": value})
    return obligations

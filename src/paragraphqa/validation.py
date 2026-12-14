"""Comptages BGP bornés et preuve témoin par le moteur historique."""
from collections import Counter, defaultdict
from time import perf_counter

from rdflib import Graph, Variable

from .patterns.model import rdf_term

LIMIT = 2500
STATES = 16000
SECONDS = None


def triple_order(triple):
    return tuple(tuple(rdf_term(term).items()) for term in triple)


def instantiate(pattern, binding):
    return tuple(tuple(binding.get(v, v) for v in t) for t in pattern)


def query(pattern, binding=None, *, projection=None, serialize=None, distinct=False):
    if serialize is None:
        def serialize(term):
            return term.n3()
    variables = (sorted({v for t in pattern for v in t if isinstance(v, Variable)})
                 if projection is None else projection)
    lines = [("SELECT DISTINCT " if distinct else "SELECT ") + (" ".join(serialize(v) for v in variables) or "*") + " WHERE {"]
    if binding:
        keys = sorted(binding)
        lines.append("  VALUES (" + " ".join(serialize(k) for k in keys) + ") { (" +
                     " ".join(serialize(binding[k]) for k in keys) + ") }")
    for triple in pattern:
        lines.append("  " + " ".join(serialize(v) for v in triple) + " .")
    return "\n".join([*lines, "}"]) + "\n"


class Matcher:
    def __init__(self, graph):
        self.graph = graph
        self.freq = Counter(p for _, p, _ in graph)

    def count(self, pattern, limit=LIMIT, states=STATES, seconds=SECONDS, accept=None, ordered=False, collect=None):
        start = perf_counter()
        deadline = None if seconds is None else start + seconds
        visited = 0
        images, injective = defaultdict(set), defaultdict(set)
        answers, exact_count = set(), 0
        proofs = set()
        witness = None
        status = "exhaustif"
        stop_reason = None
        variables = sorted({v for t in pattern for v in t if isinstance(v, Variable)})

        def walk(remaining, bindings):
            nonlocal visited, witness, exact_count, status, stop_reason
            timed_out = deadline is not None and perf_counter() >= deadline
            if timed_out or (collect is None and visited >= states):
                stop_reason = "wall_time" if timed_out else "states"
                status = "budget temps ou états dépassé"
                return
            if not remaining:
                if accept is not None and not accept(bindings):
                    return
                if exact_count >= limit:
                    stop_reason = "bindings"
                    status = "budget liaisons dépassé"
                    return
                row = tuple(bindings[v] for v in variables)
                if witness is None:
                    witness = bindings
                answers.add(row)
                proof = frozenset(instantiate(pattern, bindings))
                proofs.add(proof)
                if collect is not None:
                    collect(bindings, proof)
                exact_count += 1
                for v, value in bindings.items():
                    images[v].add(value)
                    if len(set(row)) == len(row):
                        injective[v].add(value)
                return
            current = min(remaining, key=lambda t: (
                -sum(not isinstance(x, Variable) or x in bindings for x in (t[0], t[2])),
                self.freq[t[1]], t,
            ))
            rest = [t for t in remaining if t != current]
            filtered = tuple(bindings.get(x) if isinstance(x, Variable) else x for x in current)
            options = self.graph.triples(filtered)
            if ordered:
                options = sorted(options, key=triple_order) if collect is not None else sorted(options)
            for ground in options:
                if status != "exhaustif":
                    break
                timed_out = collect is not None and deadline is not None and perf_counter() >= deadline
                if collect is not None and (visited >= states or timed_out):
                    stop_reason = "wall_time" if timed_out else "states"
                    status = "budget temps ou états dépassé"
                    break
                visited += 1
                extended = bindings.copy()
                for x, value in zip(current, ground):
                    if isinstance(x, Variable):
                        if x in extended and extended[x] != value:
                            break
                        extended[x] = value
                else:
                    walk(rest, extended)

        walk(list(pattern), {})
        exact = status == "exhaustif"
        return witness, {
            "statut": status, "liaisons_distinctes": len(answers) if exact else None,
            "preuves_distinctes": len(proofs) if exact else None,
            "images_par_variable": {str(v): len(images[v]) for v in variables} if exact else None,
            "mni_injectif_recalcule": min((len(injective[v]) for v in variables), default=0) if exact else None,
            "mni_injectif_borne_inferieure": min((len(injective[v]) for v in variables), default=0),
            "liaisons_explorees_borne_inferieure": len(answers), "etats": visited,
            "secondes": perf_counter() - start,
            **({"stop_reason": stop_reason} if collect is not None else {}),
        }


def witness_binding(pattern, witness):
    graph = Graph()
    for t in witness:
        graph.add(t)
    # La taille du graphe témoin est celle du motif.
    binding, _ = Matcher(graph).count(pattern, limit=1, ordered=True)
    return binding


def guard_accepts(guard, term):
    from rdflib import BNode, Literal, RDF, URIRef
    from rdflib.namespace import XSD

    if guard.kind == "iri":
        return isinstance(term, URIRef)
    if guard.kind == "blank":
        return isinstance(term, BNode)
    if not isinstance(term, Literal):
        return False
    if guard.kind == "literal":
        return True
    if guard.kind == "language":
        return (term.language or "").lower() == guard.value.lower()
    datatype = term.datatype or (RDF.langString if term.language else XSD.string)
    return str(datatype) == guard.value


def validate_witness(kg, pattern, binding):
    """Check the chosen assignment and every asserted triple."""
    triples = instantiate((*pattern.triples, *pattern.types), binding)
    unresolved = any(isinstance(t, Variable) for row in triples for t in row)
    guards_hold = all(guard_accepts(g, binding.get(g.variable)) for g in pattern.guards)
    if unresolved or not guards_hold or not all(t in kg.graph for t in triples):
        return {"status": "invalid", "triples": (), "reason": "unbound, guard failure or absent RDF triple"}
    return {"status": "verified", "triples": tuple(sorted(set(triples))), "reason": None}


def recompute_support(kg, pattern, budget=None):
    """Recalculate one pattern's BGP support, with nulls for unfinished counts."""
    from .configuration import ValidationBudget

    budget = budget or ValidationBudget()
    try:
        matcher = Matcher(kg.graph)
        witness, result = matcher.count(
            tuple(set((*pattern.triples, *pattern.types))), limit=budget.bindings, states=budget.states,
            seconds=budget.seconds, ordered=budget.seconds is None,
            accept=lambda row: all(guard_accepts(g, row[g.variable]) for g in pattern.guards),
        )
        exact = result["statut"] == "exhaustif"
        lower = result["liaisons_explorees_borne_inferieure"]
        return {
            "status": "exact" if exact else "partial" if lower else "unknown",
            "budget_exceeded": not exact, "reason": None if exact else result["statut"],
            "distinct_bindings": result["liaisons_distinctes"], "distinct_proofs": result["preuves_distinctes"],
            "images_by_variable": result["images_par_variable"],
            "distinct_centers": (result["images_par_variable"][str(pattern.root)]
                                 if exact and pattern.root is not None else None),
            "injective_mni": result["mni_injectif_recalcule"] if result["images_par_variable"] != {} else None,
            "bindings_lower_bound": lower,
            "injective_mni_lower_bound": result["mni_injectif_borne_inferieure"]
            if any(isinstance(v, Variable) for row in (*pattern.triples, *pattern.types) for v in row) else None,
            "witness": {str(v): rdf_term(t) for v, t in sorted(witness.items())} if witness is not None else None,
            "states": result["etats"],
        }
    except (KeyError, ValueError, TypeError) as error:
        return {"status": "error", "budget_exceeded": False, "reason": str(error),
                "distinct_bindings": None, "distinct_proofs": None, "distinct_centers": None,
                "images_by_variable": None, "injective_mni": None, "bindings_lower_bound": None,
                "injective_mni_lower_bound": None, "witness": None}

"""Identités exactes des petits BGP modulo renommage des variables."""
from collections import defaultdict
from functools import cmp_to_key
from itertools import permutations, product

from rdflib import Variable


def _lexical_tiebreak(left, right):
    for a, b in zip(left, right):
        if a != b:
            if a < b:
                return -1
            if b < a:
                return 1
            return (a.n3() > b.n3()) - (a.n3() < b.n3())
    return 0


def canonical(triples, root=None, guards=(), *, with_mapping=False, lexical_tiebreak=False):
    triples = set(triples)
    variables = {x for t in triples for x in t if isinstance(x, Variable)}
    if root is not None and root not in variables:
        raise ValueError("Le centre doit appartenir au motif")
    guards = tuple(sorted(set(guards)))
    if any(v not in variables for v, _ in guards):
        raise ValueError("Toute garde doit porter sur une variable du motif")
    colors = defaultdict(list)
    for v in sorted(variables):
        incident = []
        for t in triples:
            if v in t:
                incident.append(tuple("SELF" if x == v else "VAR" if isinstance(x, Variable) else x.n3() for x in t))
        key = (v == root, tuple(sorted(incident)), tuple(c for x, c in guards if x == v))
        colors[key].append(v)

    row_order = cmp_to_key(_lexical_tiebreak) if lexical_tiebreak else None
    best_key, best_value, best_names = None, None, None
    for order in product(*(permutations(colors[k]) for k in sorted(colors))):
        names = {v: Variable(f"v{i}") for i, v in enumerate(x for group in order for x in group)}
        rows = tuple(sorted((tuple(names.get(x, x) for x in row) for row in triples), key=row_order))
        guard_rows = tuple(sorted((names[v], code) for v, code in guards))
        renamed_root = names.get(root)
        key = (tuple(tuple(x.n3() for x in t) for t in rows),
               renamed_root.n3() if renamed_root is not None else "",
               tuple((v.n3(), c) for v, c in guard_rows))
        if best_key is None or key < best_key:
            best_key, best_value, best_names = key, (rows, renamed_root, guard_rows), names
    return (best_value, best_names) if with_mapping else best_value


def structure(witness):
    """Une ressource répétée conserve la même identité, y compris à la fermeture."""
    nodes = sorted({x for s, _, o in witness for x in (s, o)})
    names = {v: Variable(f"n{i}") for i, v in enumerate(nodes)}
    return canonical((names[s], p, names[o]) for s, p, o in witness)[0]

"""Composition bornée à partir des incidences et signatures observées."""
from collections import Counter, defaultdict
from itertools import combinations, product
from time import perf_counter

from rdflib import Literal, RDF

from .canonicalization import structure

MAX_EDGES = 5
MAX_VARS = 6
DEGREE = 48
CENTERS = 5000
PER_FAMILY = 180
SECONDS = 10


def nodes(witness):
    return {x for s, _, o in witness for x in (s, o)}


def shapes(witness):
    vertices = nodes(witness)
    unordered = {frozenset((s, o)) for s, _, o in witness if s != o}
    if any(s == o for s, _, o in witness):
        return "boucle"
    if len(unordered) < len(witness):
        return "paralleles"
    if len(unordered) >= len(vertices):
        return "cycle"
    if set.intersection(*(set((s, o)) for s, _, o in witness)):
        return "etoile"
    degrees = Counter(x for edge in unordered for x in edge)
    return "chaine" if max(degrees.values(), default=0) <= 2 else "arbre_multicentres"


def discover(index, seconds=SECONDS, max_edges=MAX_EDGES, max_vars=MAX_VARS,
             degree=DEGREE, centers_cap=CENTERS, per_family=PER_FAMILY,
             operations=180000, cycle_multiplier=3, seed=0):
    start = perf_counter()
    cutoff = None if seconds is None else start + seconds
    candidates = {}
    family_count = Counter()
    counters = Counter()
    collapsed = {}
    adjacency = defaultdict(dict)

    for center in index.edges:
        outgoing = []
        for (direction, predicate), terms in index.edges[center].items():
            if predicate == RDF.type:
                continue
            for term in terms:
                triple = (center, predicate, term) if direction == "out" else (term, predicate, center)
                outgoing.append(triple)
                if not isinstance(term, Literal):
                    adjacency[center].setdefault(term, set()).add(triple)
        collapsed[center] = sorted(set(outgoing), key=lambda t: (len(index.postings["out", t[1]]), t))[:degree]
        if len(set(outgoing)) > degree:
            counters["centres_degre_tronque"] += 1

    def exhausted():
        if counters["attempts"] >= operations:
            counters["operation_limit"] = 1
            return True
        if cutoff is not None and perf_counter() >= cutoff:
            counters["time_limit"] = 1
            return True
        return False

    def add(witness, origin):
        if exhausted():
            return
        counters["attempts"] += 1
        if len(witness) > max_edges or len(nodes(witness)) > max_vars:
            counters["ecartes_taille"] += 1
            return
        abstract = structure(witness)
        if abstract in candidates:
            return
        kind = shapes(witness)
        family = (len(witness), kind)
        allowed = per_family * (cycle_multiplier if kind == "cycle" and len(witness) >= 4 else 1)
        if family_count[family] >= allowed:
            counters["ecartes_cap_famille"] += 1
            return
        candidates[abstract] = (sorted(witness), origin, kind)
        family_count[family] += 1

    def options(witness, anchor=None):
        vertices = nodes(witness)
        by_role = {}
        for center in sorted(vertices if anchor is None else {anchor}):
            for s, p, o in collapsed.get(center, ()):
                if (s, p, o) in witness:
                    continue
                # Les fermetures gardent le voisin réel. Une branche vers l'extérieur
                # réserve deux témoins pour distinguer voisin commun et voisins différents.
                other = o if center == s else s
                key = (center, p, s == center, other if other in vertices else type(other).__name__)
                saved = by_role.setdefault(key, [])
                if len(saved) < 2:
                    saved.append((s, p, o))
        return list(dict.fromkeys(t for group in by_role.values() for t in group))

    def center_order(node):
        if seed:
            from hashlib import sha256
            return len(index.edges[node]), sha256(f"{seed}\0{node.n3()}".encode()).digest(), node
        return len(index.edges[node]), b"", node

    centers = sorted(index.edges, key=center_order)[:centers_cap]
    counters["centres_hors_budget"] = max(0, len(index.edges) - len(centers))
    # Une phase dédiée protège les fermetures de la combinatoire des arbres.
    triangles = defaultdict(dict)
    for a in centers:
        if exhausted():
            break
        neighbors = {b for b in adjacency[a] if b != a and len(adjacency[b]) <= degree}
        if len(adjacency[a]) > degree:
            continue
        for b, c in combinations(sorted(n for n in neighbors if a < n), 2):
            if c not in adjacency[b]:
                continue
            for edges in product(sorted(adjacency[a][b]), sorted(adjacency[a][c]), sorted(adjacency[b][c])):
                witness = frozenset(edges)
                add(witness, "fermeture de triangle observée")
                key = structure(witness)
                choices = options(witness)
                colors = tuple(sorted((len(index.edges[v]), tuple(sorted(index.edges[v]))) for v in nodes(witness)))
                if len(triangles[key]) < 4:
                    triangles[key].setdefault(colors, (witness, choices))
    if max_edges >= 4:
        for witnesses in triangles.values():
            for base, branches in witnesses.values():
                for extra in branches:
                    add(base | {extra}, "extension d’un triangle")
                if max_edges >= 5:
                    for first, second in combinations(branches, 2):
                        add(base | {first, second}, "composition de deux branches avec un triangle")
                        if exhausted():
                            break

    # Utilise l'index de 09-B pour agréger des étoiles exactes puis étendre leurs témoins.
    seed_groups = index.groups("sans-types")
    admissible = set(centers)
    probes = set()
    for _, group in sorted(seed_groups.items(), key=lambda item: (len(item[1]), item[0][0])):
        for center in [x for x in sorted(group, key=center_order) if x in admissible][:3]:
            local = collapsed[center]
            for size in range(1, min(3, max_edges) + 1):
                for edges in list(combinations(local[:12], size))[:45]:
                    witness = frozenset(edges)
                    probes.add(witness)
    # Les paires parallèles, les boucles et les étoiles à quatre branches
    # sont également observées à même les incidences réelles.
    for center in centers:
        if exhausted():
            break
        for triple in collapsed[center]:
            add(frozenset([triple]), "arc observé")
        for other, edges in sorted(adjacency[center].items()):
            for pair in combinations(sorted(edges)[:degree], 2):
                add(frozenset(pair), "arêtes multiples sur les mêmes termes")
    ordered = sorted(probes, key=lambda w: (len(w), sorted(w)))
    for base in ordered:
        if exhausted():
            break
        add(base, "étoile issue d’une signature orientée")
        if len(base) < max_edges:
            for branch in options(base)[:14]:
                combined = base | {branch}
                add(combined, "extension d’une étoile sur une variable partagée")
                if len(combined) < max_edges:
                    for final in options(combined)[:5]:
                        add(combined | {final}, "composition de deux étoiles avec jointure observée")
    return candidates, {"coupes": dict(counters), "secondes": perf_counter() - start,
                        "familles": {f"{size}/{kind}": n for (size, kind), n in sorted(family_count.items())}}



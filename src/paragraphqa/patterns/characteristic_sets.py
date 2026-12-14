"""Oriented characteristic-set index, adapted from experiment 09-B."""
from collections import Counter, defaultdict
from itertools import combinations, islice
from math import comb
from hashlib import sha256
from rdflib import BNode, Literal, URIRef
from rdflib.namespace import RDF, XSD

def feature(term, types):
    if isinstance(term, Literal):
        return ("literal", str(term.datatype or (RDF.langString if term.language else XSD.string)),
                term.language or "", ())
    return ("bnode" if isinstance(term, BNode) else "iri", "", "", tuple(sorted(map(str, types.get(term, ())))))


class Index:
    def __init__(self, graph):
        self.graph = graph
        self.types = defaultdict(set)
        self.edges = defaultdict(lambda: defaultdict(set))
        self.subjects = set()
        self.postings = defaultdict(set)
        for s, p, o in graph:
            self.subjects.add(s)
            self.edges[s]["out", p].add(o)
            self.postings["out", p].add(s)
            if not isinstance(o, Literal):
                self.edges[o]["in", p].add(s)
                self.postings["in", p].add(o)
            if p == RDF.type and isinstance(o, URIRef):
                self.types[s].add(o)

    def groups(self, variant):
        groups = defaultdict(list)
        for center in sorted(self.subjects if variant == "classique" else self.edges):
            keys = tuple(sorted(e for e in self.edges[center] if
                                (e[0] == "out" if variant == "classique" else True)))
            if variant == "sans-types":
                keys = tuple(e for e in keys if e[1] != RDF.type)
            if variant == "typee":
                keys = tuple(e for e in keys if e[1] != RDF.type)
                info = tuple((e, tuple(sorted({feature(t, self.types) for t in self.edges[center][e]})))
                             for e in keys)
                groups[keys, tuple(sorted(self.types[center])), info].append(center)
            else:
                groups[keys, (), ()].append(center)
        return groups

def enumerate_stars(groups, *, per_signature, per_width, max_width, seed=0):
    counts = {k: {} for k in range(1, max_width + 1)}
    trimmed = {k: {"signatures_tronquees": 0, "sous_ensembles_non_parcourus": 0,
                   "candidats_uniques_ecartes_apres_parcours": 0} for k in counts}
    for (keys, _, _), centers in sorted(groups.items(), key=lambda row: (-len(row[1]), row[0][0])):
        keys = tuple(e for e in keys if e[1] != RDF.type)
        for k, out in counts.items():
            possible = comb(len(keys), k)
            if possible > per_signature:
                trimmed[k]["signatures_tronquees"] += 1
                trimmed[k]["sous_ensembles_non_parcourus"] += possible - per_signature
            for pattern in islice(combinations(keys, k), per_signature):
                out[pattern] = out.get(pattern, 0) + len(centers)
    chosen = []
    for k, out in counts.items():
        ranked = sorted(out, key=lambda p: (-out[p], p) if not seed else
                        (-out[p], sha256(repr((seed, p)).encode()).digest(), p))
        trimmed[k]["candidats_uniques_ecartes_apres_parcours"] = max(0, len(ranked) - per_width)
        chosen.extend(ranked[:per_width])
    return chosen, trimmed

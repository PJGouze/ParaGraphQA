"""Exact versioned RDF graph canonicalization by blank-node components."""
from collections import defaultdict
from hashlib import sha256
from itertools import permutations, product
import json
from math import factorial, prod

from rdflib import BNode, Graph, Literal, URIRef

VERSION = "paragraphqa-experimental-component-c14n/1"


class SearchLimit(ValueError):
    """The prototype publishes no canonical result for a bounded-out component."""


def fixed(term):
    if isinstance(term, URIRef):
        return ("iri", str(term))
    if isinstance(term, Literal):
        return ("literal", str(term), str(term.datatype or ""), (term.language or "").lower())
    raise ValueError("Expected a fixed RDF term")


def partition(graph):
    """Partition on blank-to-blank connectivity and retain all incident triples."""
    roots = {}
    ground = []
    components = defaultdict(list)

    def root(node):
        roots.setdefault(node, node)
        while roots[node] != node:
            roots[node] = roots[roots[node]]
            node = roots[node]
        return node

    for s, p, o in graph:
        if not isinstance(p, URIRef) or not isinstance(s, (URIRef, BNode)) or not isinstance(o, (URIRef, BNode, Literal)):
            raise ValueError("Only ordinary RDF triples are supported")
        sb, ob = isinstance(s, BNode), isinstance(o, BNode)
        if sb and ob:
            roots[root(o)] = root(s)
    for s, p, o in graph:
        if isinstance(s, BNode):
            components[root(s)].append((s, p, o))
        elif isinstance(o, BNode):
            components[root(o)].append((s, p, o))
        else:
            ground.append((s, p, o))
    return ground, components.values()


def refine(nodes, triples):
    """Order stable color classes with exact anchored signatures."""
    adjacency = defaultdict(list)
    for s, p, o in triples:
        if isinstance(s, BNode):
            adjacency[s].append(("out", str(p), o))
        if isinstance(o, BNode):
            adjacency[o].append(("in", str(p), s))
    colors = dict.fromkeys(nodes, 0)
    while True:
        signatures = {node: (colors[node], tuple(sorted(
            (direction, predicate, ("blank", colors[peer]) if isinstance(peer, BNode) else fixed(peer))
            for direction, predicate, peer in adjacency[node])))
            for node in nodes}
        palette = {signature: i for i, signature in enumerate(sorted(set(signatures.values())))}
        updated = {node: palette[signature] for node, signature in signatures.items()}
        if updated == colors:
            break
        colors = updated
    classes = defaultdict(list)
    for node, color in colors.items():
        classes[color].append(node)
    return [classes[color] for color in sorted(classes)]


def component_form(triples, max_permutations):
    nodes = {term for s, _, o in triples for term in (s, o) if isinstance(term, BNode)}
    classes = refine(nodes, triples) if len(nodes) > 1 else [tuple(nodes)]
    if prod(factorial(len(group)) for group in classes) > max_permutations:
        raise SearchLimit("component permutation budget exceeded")
    prepared = [tuple(term if isinstance(term, BNode) else fixed(term) for term in row)
                for row in triples]
    best, winning = None, None
    for blocks in product(*(permutations(group) for group in classes)):
        labels = {node: i for i, node in enumerate(node for block in blocks for node in block)}
        rows = tuple(sorted(tuple(("blank", labels[t]) if isinstance(t, BNode) else t for t in row)
                            for row in prepared))
        if best is None or rows < best:
            best, winning = rows, labels
    return best, winning


def component_forms(components, max_permutations):
    if type(max_permutations) is not int or max_permutations < 1:
        raise ValueError("max_component_permutations must be positive")
    forms = []
    for triples in components:
        code, labels = component_form(triples, max_permutations)
        forms.append((code, labels, triples))
    # Keep one entry per component even when exact canonical codes are equal.
    forms.sort(key=lambda form: form[0])
    return forms


def reconstruct(ground, forms):
    result = Graph()
    for triple in ground:
        result.add(triple)
    for index, (_, labels, triples) in enumerate(forms):
        renamed = {node: BNode(f"c{index}n{slot}") for node, slot in labels.items()}
        for triple in triples:
            result.add(tuple(renamed.get(term, term) for term in triple))
    return result


def canonicalize(graph, *, max_permutations=100_000):
    ground, components = partition(graph)
    result = reconstruct(ground, component_forms(components, max_permutations))
    if len(result) != len(graph):
        raise AssertionError("Triples lost in reconstruction")
    return result


def _lines(canonical_graph):
    yield (VERSION + "\n").encode("utf-8")
    rows = sorted(tuple(("blank", str(t)) if isinstance(t, BNode) else fixed(t)
                        for t in triple) for triple in canonical_graph)
    for row in rows:
        yield (json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def serialization(canonical_graph):
    """Versioned UTF-8 bytes with exact, typed JSON term encodings."""
    return b"".join(_lines(canonical_graph))


def fingerprint(canonical_graph):
    digest = sha256()
    for line in _lines(canonical_graph):
        digest.update(line)
    return digest.hexdigest()

"""Common small RDF motif model. Observed profiles belong to evidence."""
from dataclasses import dataclass
from hashlib import sha256

from rdflib import BNode, Literal, RDF, URIRef, Variable
from rdflib.term import _is_valid_uri

from .canonicalization import canonical


def rdf_term(term):
    kind = ("variable" if isinstance(term, Variable) else "bnode" if isinstance(term, BNode)
            else "literal" if isinstance(term, Literal) else "iri")
    result = {"kind": kind, "value": str(term)}
    if kind == "literal":
        if term.datatype:
            result["datatype"] = str(term.datatype)
        if term.language:
            result["language"] = term.language
    return result


def decode_term(data):
    kind, value = data["kind"], data["value"]
    if kind == "literal":
        return Literal(value, lang=data.get("language"), datatype=data.get("datatype"), normalize=False)
    return {"iri": URIRef, "variable": Variable, "bnode": BNode}[kind](value)


def _hash(prefix, value):
    return prefix + "-" + sha256(repr(value).encode()).hexdigest()[:24]


@dataclass(frozen=True)
class Guard:
    variable: Variable
    kind: str
    value: str = ""

    def __post_init__(self):
        if not isinstance(self.variable, Variable):
            raise ValueError("A guard must target a variable")
        if self.kind == "datatype" and not _is_valid_uri(self.value):
            raise ValueError("Invalid datatype IRI")
        if self.kind not in {"iri", "blank", "literal", "datatype", "language"}:
            raise ValueError("Unsupported RDF guard")
        if bool(self.value) != (self.kind in {"datatype", "language"}):
            raise ValueError("Incorrect guard value")

    @property
    def key(self):
        return f"{self.kind}:{self.value}"


@dataclass(frozen=True)
class Pattern:
    triples: tuple
    types: tuple = ()
    guards: tuple[Guard, ...] = ()
    root: Variable | None = None

    def __post_init__(self):
        if not self.triples:
            raise ValueError("A pattern requires at least one relational arc")
        for s, p, o in (*self.triples, *self.types):
            if not isinstance(p, URIRef) or not isinstance(s, (URIRef, Variable)) or not isinstance(o, (URIRef, Literal, Variable)):
                raise ValueError("Expected IRI predicates, RDF terms or variables; use variables for anonymous motif nodes")
        if any(p != RDF.type or not isinstance(o, URIRef) for _, p, o in self.types):
            raise ValueError("Type constraints require rdf:type and a class IRI")
        variables = {t for row in (*self.triples, *self.types) for t in row if isinstance(t, Variable)}
        if len(variables) > 8:
            raise ValueError("Exact canonicalization supports at most eight variables")
        if self.root is not None and self.root not in variables or any(g.variable not in variables for g in self.guards):
            raise ValueError("Unknown variable in root or guard")

    def topology_ids(self):
        """Versioned relational multigraph identities, independent of class constraints."""
        return {
            "topology_identity_version": "2",
            "family_id": "family-v1-" + classify(self.triples)["family"],
            "directed_topology_id": _multigraph_id(self.triples, directed=True),
            "undirected_topology_id": _multigraph_id(self.triples, directed=False),
        }

    def ids(self, *, lexical_tiebreak=False):
        ordering = {"lexical_tiebreak": lexical_tiebreak}
        structural = canonical(self.triples, **ordering)[0]
        topology = _topology(self.triples)
        effective = self.triples + self.types
        guards = tuple((g.variable, g.key) for g in self.guards)
        return {
            "topology_id": _hash("top", topology),
            "structural_pattern_id": _hash("str", structural),
            "semantic_pattern_id": _hash("sem", canonical(effective, guards=guards, **ordering)),
            "rooted_pattern_id": _hash("root", canonical(effective, self.root, guards, **ordering)) if self.root is not None else None,
            "template_id": None,
        }


def _multigraph_id(triples, *, directed):
    from collections import Counter

    counts = Counter((s, o) for s, _, o in set(triples))
    if not directed:
        pairs = counts.keys() | {(o, s) for s, o in counts}
        counts = {(s, o): counts[s, o] + (counts[o, s] if s != o else 0) for s, o in pairs}
    vertices = {term for pair in counts for term in pair}
    names = {term: Variable(f"node{i}") for i, term in enumerate(vertices)}
    rows = [(names[s], URIRef(f"urn:enabling-kgrag:arc-count:{count}"), names[o])
            for (s, o), count in counts.items()]
    labels = canonical(rows)[0]
    return _hash("dtop-v2" if directed else "utop-v2",
                 tuple(tuple(t.n3() for t in row) for row in labels))


def _topology(triples):
    from collections import Counter
    counts = Counter((s, o) for s, _, o in set(triples))
    vertices = {t: Variable(f"node{i}") for i, t in enumerate({t for s, o in counts for t in (s, o)})}
    return canonical([(vertices[s], URIRef(f"urn:enabling-kgrag:edge:{n}"), vertices[o])
                      for (s, o), n in counts.items()])[0]


def classify(triples):
    """Connected classification on the undirected projection plus directed RDF tags."""
    from collections import Counter

    edges = {frozenset((s, o)) for s, _, o in triples if s != o}
    vertices = {x for s, _, o in triples for x in (s, o)}
    tags = []
    if any(s == o for s, _, o in triples):
        tags.append("loop")
    if len(edges) < len({(s, p, o) for s, p, o in triples if s != o}):
        pairs = Counter((s, o) for s, _, o in triples)
        if any(n > 1 and s != o for (s, o), n in pairs.items()):
            tags.append("parallel")
        if any((o, s) in pairs and s != o for s, o in pairs):
            tags.append("reciprocal")

    links = {v: set() for v in vertices}
    for a, b in edges:
        links[a].add(b)
        links[b].add(a)
    remain = set(vertices)
    components = 0
    while remain:
        components += 1
        frontier = [remain.pop()]
        while frontier:
            for v in links[frontier.pop()] & remain:
                remain.remove(v)
                frontier.append(v)

    if components != 1:
        family = "disconnected"
    elif len(triples) == 1:
        family = "loop" if tags else "direct"
    elif len(vertices) == len(edges) == 3:
        family = "triangle"
    elif len(edges) >= len(vertices):
        family = "cycle"
    elif set.intersection(*(set((s, o)) for s, _, o in triples)):
        family = "chain" if len(edges) == 2 else "star"
        if len(edges) == 2:
            tags.append("star")
    elif max(map(len, links.values())) <= 2:
        family = "chain"
    else:
        family = "tree"
    if components == 1 and (family in {"triangle", "cycle", "tree"} or family == "chain" and len(edges) > 2):
        tags.append("multi_center")
    return {"family": family, "tags": sorted(set(tags)), "connected_components": components}

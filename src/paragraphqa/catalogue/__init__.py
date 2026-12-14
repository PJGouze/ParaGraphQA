"""Versioned JSON graph exchange and a simple offline DOT view."""
import gzip
import json
from dataclasses import dataclass, replace
from pathlib import Path

from rdflib import Variable

from ..patterns.model import Guard, Pattern, decode_term, rdf_term


def graph_view(pattern):
    """Return directed nodes and edges for an abstract motif."""
    return _graph_view(pattern.triples, pattern.types, pattern.guards, pattern.root)


def proof_view(triples):
    """Return a separately renderable view of concrete evidence, including blank nodes."""
    from rdflib import RDF

    rows = tuple(triples)
    if any(isinstance(term, Variable) for row in rows for term in row):
        raise ValueError("Concrete evidence must not contain variables")
    return _graph_view([t for t in rows if t[1] != RDF.type], [t for t in rows if t[1] == RDF.type], (), None)


def _graph_view(relations, types, guards, root):
    terms = sorted({term for row in (*relations, *types) for term in (row[0], row[2])})
    identifiers = {term: str(term) if isinstance(term, Variable) else f"constant-{i}" for i, term in enumerate(terms)}
    # Variable names are normally canonical; a namespace avoids collisions with externally named variables.
    identifiers = {term: f"variable:{node}" if isinstance(term, Variable) else node
                   for term, node in identifiers.items()}
    edges = []
    for kind, triples in (("relation", relations), ("type", types)):
        for i, (s, p, o) in enumerate(sorted(set(triples))):
            edges.append({"id": f"{kind}-{i}", "source": identifiers[s], "target": identifiers[o],
                          "predicate": str(p), "label": str(p).rsplit("/", 1)[-1].rsplit("#", 1)[-1],
                          "kind": kind, "directed": True})
    return {"nodes": [{"id": identifiers[t], "term": rdf_term(t), "label": t.n3()} for t in terms],
            "edges": edges, "guards": [{"node": identifiers[g.variable], "kind": g.kind, "value": g.value}
                                       for g in guards],
            "root": identifiers.get(root)}


def pattern_from_view(view):
    terms = {item["id"]: decode_term(item["term"]) for item in view["nodes"]}
    from rdflib import URIRef

    rows = {"relation": [], "type": []}
    for edge in view["edges"]:
        rows[edge["kind"]].append((terms[edge["source"]], URIRef(edge["predicate"]), terms[edge["target"]]))
    return Pattern(tuple(rows["relation"]), tuple(rows["type"]), tuple(
        Guard(terms[g["node"]], g["kind"], g["value"]) for g in view["guards"]), terms.get(view["root"]))


def export_dot(view, destination):
    quote = lambda value: json.dumps(value, ensure_ascii=False)
    lines = ["digraph motif {", "  rankdir=LR;"]
    for n in view["nodes"]:
        lines.append(f"  {quote(n['id'])} [label={quote(n['label'])}];")
    for edge in view["edges"]:
        lines.append(f"  {quote(edge['source'])} -> {quote(edge['target'])} [label={quote(edge['label'])}];")
    Path(destination).write_text("\n".join([*lines, "}"]) + "\n", encoding="utf-8")


@dataclass(frozen=True)
class Catalogue:
    document: dict

    def inspect(self, identifier):
        for record in self.document["patterns"]:
            if identifier in (record["identifiers"]["structural_pattern_id"], record["identifiers"]["semantic_pattern_id"]) or any(
                r["id"] == identifier for r in record["possible_roots"]
            ):
                return record
        raise KeyError(identifier)

    def pattern(self, identifier):
        record = self.inspect(identifier)
        pattern = pattern_from_view(record["graph"])
        for root in record["possible_roots"]:
            if root["id"] == identifier:
                term_id = root["node_ids"][0]
                term = next(n["term"] for n in record["graph"]["nodes"] if n["id"] == term_id)
                return replace(pattern, root=decode_term(term))
        return pattern

    def export(self, destination):
        path = Path(destination)
        payload = (json.dumps(self.document, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()
        path.write_bytes(gzip.compress(payload, mtime=0) if path.suffix == ".gz" else payload)

    @classmethod
    def load(cls, source):
        path = Path(source)
        raw = path.read_bytes()
        data = json.loads(gzip.decompress(raw) if path.suffix == ".gz" else raw)
        if data.get("schema_version") != "0.1.0" or not isinstance(data.get("patterns"), list):
            raise ValueError("Unsupported catalogue schema")
        return cls(data)

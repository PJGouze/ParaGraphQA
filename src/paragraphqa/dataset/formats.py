"""Lossless JSON, JSONL and RDF interchange for supervision or evaluation."""
from io import BytesIO
import json

from rdflib import Graph, Literal, Namespace, RDF, URIRef

from ..sampling.capacity_composer import fingerprint
from ..snapshot_identity import FIELD
from .records import validate_records

FORMATS = ("json", "jsonl", "nt")
DS = Namespace("urn:enabling-kgrag:dataset:v1:")
FIELDS = ("Eq", "Ea", "Ga", "Gq")


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _rdf(records, evaluation):
    graph = Graph()
    graph.add((DS.dataset, RDF.type, DS.Evaluation if evaluation else DS.Supervision))
    terms, values = {}, set()

    def term_node(term, scope):
        key = _json([scope if term["kind"] == "bnode" else None, term])
        if key in terms:
            return terms[key]
        node = DS["term-" + fingerprint(key)]
        terms[key] = node
        kind = term["kind"]
        graph.add((node, RDF.type, DS[kind]))
        graph.add((node, RDF.value, URIRef(term["value"]) if kind == "iri" else Literal(term["value"])))
        if kind == "bnode":
            graph.add((node, DS.snapshot, Literal(scope)))
        if "datatype" in term:
            graph.add((node, DS.datatype, URIRef(term["datatype"])))
        if "language" in term:
            graph.add((node, DS.language, Literal(term["language"])))
        return node

    for index, row in enumerate(records):
        node = DS[f"record-{index}"]
        graph.add((DS.dataset, DS.member, node))
        graph.add((node, DS.position, Literal(index)))
        for key in ("schema_version", "id", "q", "snapshot"):
            graph.add((node, DS[key], Literal(row[key])))
        if FIELD in row:
            graph.add((node, DS[FIELD], Literal(row[FIELD])))
        if "metadata" in row:
            graph.add((node, DS.metadata, Literal(_json(row["metadata"]), datatype=RDF.JSON)))
        for key in FIELDS:
            if key not in row:
                continue
            data = row[key]
            scope = row["snapshot"]
            collection = DS["values-" + fingerprint([scope, key, data])]
            graph.add((node, DS[key], collection))
            if collection in values:
                continue
            values.add(collection)
            indexed = sorted(data.items()) if key == "Eq" else enumerate(data)
            for position, entry in indexed:
                child = URIRef(f"{collection}-{fingerprint(position)}")
                graph.add((collection, DS.member, child))
                graph.add((child, DS.position, Literal(position)))
                for column, term in enumerate([entry] if key == "Eq" else entry):
                    graph.add((child, URIRef(str(RDF) + f"_{column + 1}"), term_node(term, scope)))
    # All identifiers and triple ordering are deterministic.
    buffer = BytesIO()
    graph.serialize(destination=buffer, format="nt", encoding="utf-8")
    return b"\n".join(sorted(buffer.getvalue().splitlines())) + b"\n"


def _from_rdf(data, evaluation):
    graph = Graph().parse(data=data, format="nt")
    used = set()

    def one(node, predicate, *, optional=False):
        values = list(graph.objects(node, predicate))
        if len(values) != 1 and not (optional and not values):
            raise ValueError(f"Expected exactly one {predicate} on {node}")
        if values:
            used.add((node, predicate, values[0]))
            return values[0]
        return None

    def indexed(node, convert):
        entries = {}
        for child in graph.objects(node, DS.member):
            used.add((node, DS.member, child))
            position = convert(one(child, DS.position))
            if position in entries:
                raise ValueError("Duplicate position")
            entries[position] = child
        if convert is int and sorted(entries) != list(range(len(entries))):
            raise ValueError("Noncontiguous positions")
        return sorted(entries.items())

    def term(node, scope):
        kinds = {DS.iri: "iri", DS.literal: "literal", DS.bnode: "bnode"}
        kind = kinds[one(node, RDF.type)]
        value = one(node, RDF.value)
        if not isinstance(value, URIRef if kind == "iri" else Literal):
            raise ValueError("Invalid RDF term value")
        result = {"kind": kind, "value": str(value)}
        if kind == "bnode" and str(one(node, DS.snapshot)) != scope:
            raise ValueError("Blank node scope mismatch")
        for key in ("datatype", "language"):
            value = one(node, DS[key], optional=True)
            if value is not None:
                result[key] = str(value)
        return result

    if one(DS.dataset, RDF.type) != (DS.Evaluation if evaluation else DS.Supervision):
        raise ValueError("Unexpected RDF dataset role")
    records, cached = [], {}
    for _, node in indexed(DS.dataset, int):
        row = {key: str(one(node, DS[key])) for key in ("schema_version", "id", "q", "snapshot")}
        mode = one(node, DS[FIELD], optional=True)
        if mode is not None:
            row[FIELD] = str(mode)
        if not evaluation:
            row["metadata"] = json.loads(str(one(node, DS.metadata)))
        for key in (("Eq", "Gq") if evaluation else FIELDS):
            collection = one(node, DS[key], optional=key == "Gq")
            if collection is None:
                continue
            cache_key = collection, row["snapshot"], key
            if cache_key not in cached:
                if key == "Eq":
                    cached[cache_key] = {role: term(one(child, URIRef(str(RDF) + "_1")), row["snapshot"])
                                         for role, child in indexed(collection, str)}
                else:
                    arity = len(row["metadata"]["answer_columns"]) if key == "Ea" else 3
                    cached[cache_key] = [
                        [term(one(child, URIRef(str(RDF) + f"_{i + 1}")), row["snapshot"]) for i in range(arity)]
                        for _, child in indexed(collection, int)
                    ]
            row[key] = cached[cache_key]
        records.append(row)
    if len(used) != len(graph):
        raise ValueError("Unexpected RDF properties or unreferenced data")
    return records


def dumps(records, format, *, evaluation=False):
    validate_records(records, evaluation=evaluation)
    if format == "json":
        return (_json(records) + "\n").encode()
    if format == "jsonl":
        return "".join(_json(row) + "\n" for row in records).encode()
    if format == "nt":
        return _rdf(records, evaluation)
    raise ValueError("Unsupported dataset format")


def loads(data, format, *, evaluation=False):
    if format == "json":
        records = json.loads(data)
    elif format == "jsonl":
        records = [json.loads(line) for line in data.splitlines() if line.strip()]
    elif format == "nt":
        records = _from_rdf(data, evaluation)
    else:
        raise ValueError("Unsupported dataset format")
    if not isinstance(records, list):
        raise ValueError("Expected a dataset array")
    return validate_records(records, evaluation=evaluation)

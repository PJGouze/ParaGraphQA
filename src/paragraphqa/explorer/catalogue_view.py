"""Validated load, local search and portable catalogue metadata."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from gzip import GzipFile
from importlib.resources import files
from io import BytesIO
import json
import re

from rdflib import Literal, URIRef
from rdflib.namespace import split_uri

from paragraphqa import Catalogue
from paragraphqa.ingestion import LEXICAL

CATALOGUE_CAP = 128 * 1024 * 1024


def read_catalogue(raw):
    from jsonschema import Draft202012Validator, ValidationError

    if raw[:2] == b"\x1f\x8b":
        with GzipFile(fileobj=BytesIO(raw)) as stream:
            raw = stream.read(CATALOGUE_CAP + 1)
    if len(raw) > CATALOGUE_CAP:
        raise ValueError("Catalogue exceeds 128 MiB of uncompressed JSON")
    data = json.loads(raw)
    schema = json.loads(files("paragraphqa.catalogue").joinpath("schema.json").read_text())
    try:
        Draft202012Validator(schema).validate(data)
    except ValidationError as error:
        raise ValueError("Catalogue schema mismatch at " + error.json_path) from error
    ids = set()
    for row in data["patterns"]:
        identifier = row["identifiers"]["structural_pattern_id"]
        if identifier in ids:
            raise ValueError("Duplicate structural motif identifier")
        ids.add(identifier)
        view = row["graph"]
        nodes = {n["id"] for n in view["nodes"]}
        if any(n["term"]["kind"] == "variable" and not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", n["term"]["value"])
               for n in view["nodes"]):
            raise ValueError(f"Invalid SPARQL variable name in {identifier}")
        edges = {e["id"] for e in view["edges"]}
        if len(nodes) != len(view["nodes"]) or len(edges) != len(view["edges"]):
            raise ValueError(f"Duplicate graph element identifier in {identifier}")
        references = [n for e in view["edges"] for n in (e["source"], e["target"])]
        references.extend(g["node"] for g in view["guards"])
        references.extend(n for root in row["possible_roots"] for n in root["node_ids"])
        if view["root"] is not None:
            references.append(view["root"])
        if any(n not in nodes for n in references):
            raise ValueError(f"Dangling node reference in {identifier}")
    return Catalogue(data)


def matches_kg(catalogue, kg):
    return catalogue.document["kg"]["graph_sha256"] == kg.metadata["graph_sha256"]


def overview(kg):
    iris = {t for row in kg.graph for t in row if isinstance(t, URIRef)}
    registered = sorted(((prefix, str(namespace)) for prefix, namespace in kg.graph.namespaces()),
                        key=lambda pair: (-len(pair[1]), pair[0]))
    used = Counter()
    for iri in iris:
        uri = str(iri)
        found = next((ns for _, ns in registered if uri.startswith(ns) and uri != ns), None)
        if found is None:
            try:
                found, _ = split_uri(uri)
            except ValueError:
                continue
        used[found] += 1
    return {"predicates": dict(Counter(str(p) for p in kg.graph.predicates()).most_common()),
            "namespaces": dict(sorted(used.items(), key=lambda x: (-x[1], x[0]))),
            "lexical_predicates": dict(Counter(str(p) for _, p, o in kg.graph if p in LEXICAL and isinstance(o, Literal)))}


def public_metadata(catalogue):
    """Portable metadata only. Archive paths and parser text remain in original catalogue."""
    def portable(metadata):
        if metadata is None:
            return None
        return {k: v for k, v in metadata.items() if k not in {"source", "parse_warnings"}} | {
            "parse_warning_count": sum(w["count"] for w in metadata["parse_warnings"]),
        }
    return {"schema_version": catalogue.document["schema_version"],
            "kg": portable(catalogue.document["kg"]), "ontology": portable(catalogue.document.get("ontology")),
            "components": catalogue.document["components"], "configuration": catalogue.document["configuration"]}


def directed_cycle(view):
    adjacency = defaultdict(set)
    for edge in view["edges"]:
        if edge["kind"] == "relation":
            adjacency[edge["source"]].add(edge["target"])
    active, visited = set(), set()

    def walk(node):
        if node in active:
            return True
        if node in visited:
            return False
        active.add(node)
        if any(walk(neighbor) for neighbor in adjacency[node]):
            return True
        active.remove(node)
        visited.add(node)
        return False

    return any(walk(n["id"]) for n in view["nodes"])


def _facts(record):
    view = record["graph"]
    spans = Counter()
    for edge in view["edges"]:
        if edge["kind"] == "relation":
            spans.update((edge["source"], edge["target"]))
    variables = {n["id"] for n in view["nodes"] if n["term"]["kind"] == "variable"}
    observed = record["observed_profiles"].values()
    constraint_types = {triple[2]["value"] for triple in record["effective_constraints"]["types"]}
    classes = {c for profile in observed for c in profile.get("observed_types", [])}
    literals = any(n["term"]["kind"] == "literal" for n in view["nodes"]) or any(
        profile.get("term", {}).get("kind") == "literal" for profile in observed)
    identifiers = record["identifiers"]
    text = [x for x in identifiers.values() if x]
    text.extend(root["id"] for root in record["possible_roots"])
    for node in view["nodes"]:
        text.extend((node["label"], node["term"]["value"]))
    for edge in view["edges"]:
        text.extend((edge["label"], edge["predicate"]))
    for profile in observed:
        text.extend((profile.get("term", {}).get("value", ""), *(item["value"] for item in profile.get("labels", []))))
    text.extend(classes | constraint_types)
    return {"identifier": identifiers["structural_pattern_id"], "family": record["topology"]["family"],
            "arcs": sum(e["kind"] == "relation" for e in view["edges"]), "variables": len(variables),
            "predicates": {e["predicate"] for e in view["edges"]}, "classes": classes, "types": constraint_types,
            "methods": {p["method"] for p in record["provenance"]}, "literals": literals,
            "shared": any(spans[v] > 1 for v in variables),
            "text": "\n".join(text).casefold(), "record": record}


@dataclass(frozen=True)
class Filters:
    query: str = ""
    family: str = ""
    arcs: int | None = None
    variables: int | None = None
    predicate: str = ""
    observed_class: str = ""
    required_type: str = ""
    method: str = ""
    status: str = ""
    min_support: int | None = None
    support_availability: str = ""
    literals: bool | None = None
    shared: bool | None = None
    support_basis: str = "bindings"


def index_catalogue(catalogue):
    return [_facts(record) for record in catalogue.document["patterns"]]


def filter_patterns(index, filters, measures=None):
    selected = []
    for row in index:
        native = row["record"]["validation"]
        measured = (measures or {}).get(row["identifier"], {})
        status = measured.get("status", native["support_status"])
        support = measured.get("distinct_bindings", native["distinct_bindings"])
        if filters.support_basis == "root_centers":
            root_counts = [r["distinct_centers"] for r in row["record"]["possible_roots"]
                           if r["distinct_centers"] is not None]
            support = max(root_counts, default=None)
            status = "exact" if support is not None else "unknown"
        if (filters.query.casefold().strip() not in row["text"]
                or filters.family and filters.family != row["family"]
                or filters.arcs is not None and filters.arcs != row["arcs"]
                or filters.variables is not None and filters.variables != row["variables"]
                or filters.predicate and filters.predicate not in row["predicates"]
                or filters.observed_class and filters.observed_class not in row["classes"]
                or filters.required_type and filters.required_type not in row["types"]
                or filters.method and filters.method not in row["methods"]
                or filters.status and filters.status != status
                or filters.literals is not None and row["literals"] != filters.literals
                or filters.shared is not None and row["shared"] != filters.shared
                or filters.min_support is not None and (support is None or support < filters.min_support)
                or filters.support_availability == "known" and support is None
                or filters.support_availability == "unknown" and support is not None):
            continue
        selected.append(row)
    return selected


def paginate(rows, page, size):
    if size <= 0:
        raise ValueError("page size must be positive")
    pages = max(1, (len(rows) + size - 1) // size)
    page = min(max(page, 1), pages)
    return rows[(page - 1) * size:page * size], page, pages

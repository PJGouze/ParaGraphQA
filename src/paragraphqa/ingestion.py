"""Local RDF ingestion preserving literals as RDFLib stores them."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
import logging
from pathlib import Path
import threading
import warnings

import rdflib
from rdflib import BNode, Graph, Literal, URIRef
from rdflib.compare import to_canonical_graph
from rdflib.namespace import DCTERMS, FOAF, RDF, RDFS, SKOS

from . import component_canonicalization as components
from .snapshot_identity import COMPONENT_ID, FIELD, MODES, identity

_PARSE_LOCK = threading.RLock()
_FORMATS = {"ttl": "turtle", "turtle": "turtle", "nt": "nt", "ntriples": "nt", "n-triples": "nt"}
LEXICAL = frozenset((RDFS.label, SKOS.prefLabel, SKOS.altLabel, FOAF.name, DCTERMS.title))


@dataclass(frozen=True)
class KnowledgeGraph:
    graph: Graph
    metadata: dict
    ontology: "KnowledgeGraph | None" = None

    @property
    def canonicalization(self):
        return identity(self.metadata)


def canonical_graph(graph):
    """Use incident signatures for independent blank nodes, RDFLib otherwise."""
    result = Graph()
    incident = defaultdict(list)
    for prefix, namespace in graph.namespaces():
        result.bind(prefix, namespace)
    for s, p, o in graph:
        if isinstance(s, BNode) and isinstance(o, BNode):
            for triple in to_canonical_graph(graph):
                result.add(triple)
            return result
        if isinstance(s, BNode):
            incident[s].append((None, p, o))
        elif isinstance(o, BNode):
            incident[o].append((s, p, None))
        else:
            result.add((s, p, o))

    def signature(rows):
        return sorted(tuple(t.n3() if t is not None else "" for t in row) for row in rows)

    for number, rows in enumerate(sorted(incident.values(), key=signature)):
        node = BNode(f"c{number}")
        for row in rows:
            result.add(tuple(node if t is None else t for t in row))
    return result


def _load(source, fmt, role, canonicalization, max_component_permutations):
    diagnostics = []
    checksum = None
    path = None
    if isinstance(source, Graph):
        if fmt is not None:
            raise ValueError("A format is only applicable to a local file")
        graph = source
        fmt = "rdflib-graph"
    else:
        path = Path(source).resolve(strict=True)
        if not path.is_file():
            raise ValueError("Expected a local RDF file")
        fmt = _FORMATS.get((fmt or path.suffix[1:]).lower())
        if fmt is None:
            raise ValueError("Specify turtle or nt format")
        raw = path.read_bytes()
        checksum = sha256(raw).hexdigest()
        logger = logging.getLogger("rdflib")

        class Capture(logging.Handler):
            def emit(self, record):
                if record.thread == threading.get_ident():
                    diagnostics.append(record.getMessage())

        with _PARSE_LOCK, warnings.catch_warnings(record=True) as caught:
            handler = Capture(logging.WARNING)
            logger.addHandler(handler)
            previous = rdflib.NORMALIZE_LITERALS
            rdflib.NORMALIZE_LITERALS = False
            try:
                graph = Graph().parse(data=raw, publicID=path.as_uri(), format=fmt)
            finally:
                rdflib.NORMALIZE_LITERALS = previous
                logger.removeHandler(handler)
            diagnostics.extend(str(w.message) for w in caught)
    canonical_metadata = {}
    if canonicalization == "component":
        normalized = components.canonicalize(graph, max_permutations=max_component_permutations)
        graph_hash = components.fingerprint(normalized)
        canonical_metadata[FIELD] = COMPONENT_ID
    else:
        normalized = canonical_graph(graph)
        lines = sorted(" ".join(t.n3() for t in row) for row in normalized)
        graph_hash = sha256("\n".join(lines).encode()).hexdigest()
    terms = {t for triple in normalized for t in triple}
    classes = Counter(str(o) for o in normalized.objects(None, RDF.type) if isinstance(o, URIRef))
    lexical = {s for s, p, o in normalized if p in LEXICAL and isinstance(o, Literal)}
    metadata = {
        **canonical_metadata,
        "role": role, "source": str(path) if path else None, "format": fmt, "file_sha256": checksum,
        "graph_sha256": graph_hash, "triples": len(normalized),
        "resources": sum(isinstance(t, (URIRef, BNode)) for t in terms),
        "iri_terms": sum(isinstance(t, URIRef) for t in terms), "predicates": len(set(normalized.predicates())),
        "explicit_classes": dict(sorted(classes.items())), "blank_nodes": sum(isinstance(t, BNode) for t in terms),
        "literals": sum(isinstance(t, Literal) for t in terms), "lexical_subjects": len(lexical),
        "namespaces": [list(pair) for pair in sorted((str(prefix or ""), str(iri))
                                                     for prefix, iri in normalized.namespaces())],
        "parse_warnings": [{"message": msg, "count": n} for msg, n in sorted(Counter(diagnostics).items())],
        "literal_policy": "parsed with normalization disabled" if path else "terms as supplied by caller",
    }
    return KnowledgeGraph(normalized, metadata)


def load_kg(source, *, format=None, ontology=None, ontology_format=None,
            canonicalization="legacy", max_component_permutations=100_000):
    """Load Turtle, N-Triples or an RDFLib Graph and optionally separate metadata."""
    if canonicalization not in MODES:
        raise ValueError("Unknown snapshot canonicalization strategy")
    kg = _load(source, format, "instances", canonicalization, max_component_permutations)
    schema = (_load(ontology, ontology_format, "ontology", canonicalization, max_component_permutations)
              if ontology is not None else None)
    return KnowledgeGraph(kg.graph, kg.metadata, schema)

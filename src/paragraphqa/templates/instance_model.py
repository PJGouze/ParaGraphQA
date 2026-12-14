"""Graph-scoped, role-preserving identities and JSON instances."""
import json
from pathlib import Path

from rdflib import BNode, Literal, URIRef

from ..patterns.canonicalization import canonical
from ..patterns.model import _hash, decode_term, rdf_term
from .model import MULTIVARIABLE_VERSION

VERSION = "0.1.0"


def term_key(term):
    """Stable serialization of RDF identity, including lexical form and datatype."""
    value = rdf_term(term)
    if "language" in value:
        value["language"] = value["language"].lower()
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def instance_id(template, parameters, graph_fingerprint):
    """Quotient a complete parameter assignment by role-preserving automorphisms."""
    if set(parameters) != set(template.parameter_variables):
        raise ValueError("An instance identity requires exactly the declared parameter variables")
    if any(not isinstance(term, (BNode, Literal, URIRef)) for term in parameters.values()):
        raise ValueError("Instance parameters must be concrete terms")
    colors = [(v, f"role:{role}") for role, variables in (
        ("answer", template.answer_variables), ("input", template.parameter_variables),
        ("existential", template.existential_variables),
    ) for v in variables]
    if template.multivariable:
        # Swapping inputs together with answer positions can transpose the tuple relation.
        colors.extend((v, f"answer-column:{index}") for index, v in enumerate(template.answer_variables))
    colors.extend((g.variable, f"guard:{g.kind}:{g.value.lower() if g.kind == 'language' else g.value}")
                  for g in template.guards)
    colors.extend((variable, "bound:" + term_key(term)) for variable, term in parameters.items())
    key = canonical(template.triples, guards=colors, lexical_tiebreak=True)
    return _hash("inst", (template.template_id, graph_fingerprint, key))


def json_bytes(document):
    return (json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
            + "\n").encode("utf-8")


def save_instance(document, destination):
    Path(destination).write_bytes(json_bytes(document))


def answer_columns(document):
    """Read declared answer columns from scalar or tuple instance documents."""
    return tuple(document["answer_variables"]) if "answer_variables" in document else (document["answer_variable"],)


def answer_terms(answer):
    """Decode an answer as an ordered tuple for either exchange version."""
    return tuple(map(decode_term, answer if isinstance(answer, list) else (answer,)))


def load_instance(source):
    doc = json.loads(Path(source).read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or doc.get("schema_version") not in (VERSION, MULTIVARIABLE_VERSION):
        raise ValueError("Unsupported instance schema version")
    required = {"instance_id", "template_id", "graph_fingerprint", "parameters", "answers",
                "answer_cardinality", "evidence_by_answer", "completeness_status"}
    multi = doc["schema_version"] == MULTIVARIABLE_VERSION
    required.add("answer_variables" if multi else "answer_variable")
    if not required <= doc.keys() or len(doc["answers"]) != doc["answer_cardinality"]:
        raise ValueError("Incomplete or inconsistent instance document")
    if multi:
        columns = doc["answer_variables"]
        if (not isinstance(columns, list) or len(columns) < 2 or "answer_variable" in doc
                or any(not isinstance(column, str) for column in columns)
                or len(set(columns)) != len(columns)):
            raise ValueError("Invalid answer columns")
        if any(not isinstance(row, list) or len(row) != len(columns) for row in doc["answers"]):
            raise ValueError("Answer tuple arity differs from the declared columns")
        if len(set(map(answer_terms, doc["answers"]))) != len(doc["answers"]):
            raise ValueError("Duplicate answer tuple")
    if [item["answer"] for item in doc["evidence_by_answer"]] != doc["answers"]:
        raise ValueError("Evidence groups must follow the exact RDF answer sequence")
    for group in doc["evidence_by_answer"]:
        if any(type(row["proof_index"]) is not int or not 0 <= row["proof_index"] < len(group["proofs"])
               for row in group["bindings"]):
            raise ValueError("Invalid proof reference")
    return doc

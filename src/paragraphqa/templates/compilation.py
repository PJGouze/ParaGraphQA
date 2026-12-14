"""Compile the local SELECT/BGP/VALUES fragment without dropping constraints."""
from dataclasses import dataclass
import json

from pyparsing import ParseBaseException
from rdflib import BNode, Literal, URIRef
from rdflib.plugins.sparql import prepareQuery

from ..evidence.reconstruction import motifs, reconstruire
from ..validation import query
from .model import check_term


class UnsupportedCompilation(ValueError):
    """The contract or binding is outside the historical proof fragment."""


@dataclass(frozen=True)
class CompiledTemplate:
    answer_query: str
    evidence_query: str


def check_parameters(template, parameters):
    if set(parameters) != set(template.parameter_variables):
        raise ValueError("Bind exactly the declared parameter variables")
    for term in parameters.values():
        if not isinstance(term, (URIRef, Literal, BNode)):
            raise ValueError("Parameters must be concrete RDF terms")
        if not isinstance(term, BNode):
            check_term(term)


def parameter_status(term):
    if isinstance(term, BNode):
        return "graph-local-bnode"
    if isinstance(term, (URIRef, Literal)):
        check_term(term)
        return "portable-rdf-term"
    raise ValueError("Expected a concrete RDF term")


def _sparql_term(term):
    if not isinstance(term, Literal):
        return term.n3()
    # Escape tabs and line breaks so the SPARQL parser does not expand raw
    # tabs or reinterpret embedded quotes in a long string.
    lexical = json.dumps(str(term), ensure_ascii=False)
    if term.language:
        return lexical + "@" + term.language
    if term.datatype:
        return lexical + "^^" + term.datatype.n3()
    return lexical


def _render(template, parameters):
    triples = tuple(sorted(template.triples, key=lambda row: tuple(t.n3() for t in row)))
    evidence_query = query(triples, parameters, serialize=_sparql_term)
    answer_query = query(triples, parameters, projection=template.answer_variables,
                         serialize=_sparql_term, distinct=template.multivariable)
    # Check what RDFLib will actually pass to the historical evaluator. Its
    # parser can normalize lexical forms of typed literals.
    try:
        algebra = prepareQuery(evidence_query).algebra
        tables = []
        parsed = motifs(algebra.p.p, tables)
        if set(triples) != set(parsed) or tables != ([[parameters]] if parameters else []):
            raise ValueError("RDF terms changed during SPARQL parsing")
    except (ValueError, TypeError) as exc:
        raise UnsupportedCompilation(str(exc)) from exc
    except ParseBaseException as exc:
        raise UnsupportedCompilation("SPARQL parser rejected a serialized RDF term") from exc
    return CompiledTemplate(answer_query, evidence_query)


def compile_template(template, parameters=None):
    """Compile unbound query skeletons, or bind every parameter via one VALUES row."""
    if template.guards:
        raise UnsupportedCompilation("RDF guards require internal validation; FILTER is unsupported")
    if parameters is not None:
        check_parameters(template, parameters)
        if any(isinstance(value, BNode) for value in parameters.values()):
            raise UnsupportedCompilation("Graph-local blank nodes cannot be bound using portable VALUES")
    return _render(template, dict(parameters or {}))


def reconstruct_template(graph, template, parameters=None):
    """Execute the evidence projection and deduplicate only the answer projection."""
    if template.parameter_variables and parameters is None:
        raise ValueError("Evaluation requires an explicit parameter assignment")
    compiled = compile_template(template, parameters)
    evidence = reconstruire(graph, compiled.evidence_query)
    answers = {tuple(binding[v] for v in template.answer_variables) for binding, _ in evidence["solutions"]}
    ordered = sorted(answers, key=lambda row: tuple(t.n3() for t in row))
    return {"answers": ordered, "solutions": evidence["solutions"],
            "answer_binding_status": [tuple(parameter_status(t) for t in row) for row in ordered]}

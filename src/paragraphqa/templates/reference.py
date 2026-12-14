"""Bounded reference answers and exhaustive RDF answer graphs on a frozen snapshot."""
from collections import defaultdict
from dataclasses import dataclass, field
from time import perf_counter
import resource
import sys

from rdflib import Graph, Variable
from rdflib.plugins.sparql.evaluate import evalBGP
from rdflib.plugins.sparql.sparql import QueryContext

from ..configuration import ValidationBudget, positive_integer, positive_seconds
from ..patterns.model import rdf_term
from ..snapshot_identity import fields
from ..validation import guard_accepts, triple_order
from .compilation import check_parameters
from .instance_model import instance_id, json_bytes, term_key
from .instantiation import _graph_matcher, _search

VERSION = "0.3.0"


@dataclass(frozen=True)
class ReferenceBudget:
    search: ValidationBudget = field(default_factory=ValidationBudget)
    max_answers: int = 2500
    max_graph_triples: int = 12000
    max_graph_bytes: int = 4_000_000
    max_retained_bindings: int = 64
    max_oracle_bindings: int = 2500
    oracle_seconds: float | None = None

    def __post_init__(self):
        if not isinstance(self.search, ValidationBudget):
            raise ValueError("Expected a ValidationBudget for search")
        for key in ("max_answers", "max_graph_triples", "max_graph_bytes", "max_oracle_bindings"):
            positive_integer(getattr(self, key), key)
        if type(self.max_retained_bindings) is not int or self.max_retained_bindings < 0:
            raise ValueError("max_retained_bindings must be a nonnegative integer")
        positive_seconds(self.oracle_seconds, "oracle_seconds")

    @classmethod
    def from_dict(cls, raw):
        options = dict(raw)
        if "search" in options:
            options["search"] = ValidationBudget(**options["search"])
        return cls(**options)


def _rss_bytes():
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return rss if sys.platform == "darwin" else rss * 1024


def _oracle_order(template, parameters):
    """Choose a connected, bound-first evaluation order for RDFLib's BGP iterator."""
    remaining = set(template.triples)
    bound = set(parameters)
    while remaining:
        def key(triple):
            return (-sum(term in bound for term in triple),
                    -sum(not isinstance(term, Variable) for term in triple),
                    triple_order(triple))

        row = min(remaining, key=key)
        remaining.remove(row)
        bound.update(term for term in row if isinstance(term, Variable))
        yield row


def _oracle_bindings(graph, template, parameters, budget):
    order = list(_oracle_order(template, parameters))
    start = perf_counter()
    for index, row in enumerate(evalBGP(QueryContext(graph, initBindings=parameters), order)):
        if index >= budget.max_oracle_bindings:
            raise TimeoutError("oracle_bindings")
        if budget.oracle_seconds is not None and perf_counter() - start >= budget.oracle_seconds:
            raise TimeoutError("oracle_wall_time")
        if all(guard_accepts(guard, row[guard.variable]) for guard in template.guards):
            yield row
    if budget.oracle_seconds is not None and perf_counter() - start >= budget.oracle_seconds:
        raise TimeoutError("oracle_wall_time")


def verify_reference(graph, template, parameters, answers, triples, budget=None, *, expected_bindings=None):
    """Compare snapshot-scoped triples, independent complete witnesses and both projections."""
    budget = budget or ReferenceBudget()
    check_parameters(template, parameters)
    source_answers, source_union = set(), set()
    bindings = 0
    for row in _oracle_bindings(graph, template, parameters, budget):
        bindings += 1
        source_answers.add(tuple(row[v] for v in template.answer_variables))
        source_union.update(tuple(row[t] if isinstance(t, Variable) else t for t in pattern)
                            for pattern in template.triples)

    answer_graph = Graph()
    for row in triples:
        answer_graph.add(row)
    projected = {tuple(row[v] for v in template.answer_variables)
                 for row in _oracle_bindings(answer_graph, template, parameters, budget)}
    return {
        "source_answers_equal": source_answers == answers,
        "graph_answers_equal": projected == answers,
        "witness_union_equal": source_union == triples,
        "source_contains_graph": all(row in graph for row in triples),
        **({"satisfying_bindings_equal": bindings == expected_bindings} if expected_bindings is not None else {}),
    }


def _row_terms(row):
    return [rdf_term(term) for term in row]


def instantiate_reference(kg, template, parameters, budget=None, *, matcher=None, measure=False):
    """Return one versioned reference or diagnostic, leaving legacy exports unchanged."""
    check_parameters(template, parameters)
    budget = budget or ReferenceBudget()
    matcher = _graph_matcher(kg, matcher)
    answers, union, proofs, retained_proofs = set(), set(), set(), set()
    retained = defaultdict(list)
    bindings = kept = 0
    graph_bytes = 2  # JSON array brackets, excluding the enclosing record.
    answer_stop = graph_stop = None
    graph_seconds = 0.0

    def collect(binding, proof):
        nonlocal bindings, kept, graph_bytes, answer_stop, graph_stop, graph_seconds
        bindings += 1
        proofs.add(proof)
        answer = tuple(binding[v] for v in template.answer_variables)
        if answer not in answers and not answer_stop:
            if len(answers) == budget.max_answers:
                answer_stop = "answer_tuples"
            else:
                answers.add(answer)
        if kept < budget.max_retained_bindings:
            retained[answer].append((binding, proof))
            retained_proofs.add(proof)
            kept += 1
        if graph_stop:
            return
        started = perf_counter()
        for row in sorted(proof - union, key=triple_order):
            size = len(json_bytes(_row_terms(row))) - 1 + bool(union)
            if len(union) == budget.max_graph_triples or graph_bytes + size > budget.max_graph_bytes:
                graph_stop = "graph_triples" if len(union) == budget.max_graph_triples else "graph_bytes"
                break
            graph_bytes += size
            union.add(row)
        graph_seconds += perf_counter() - started

    if graph_bytes > budget.max_graph_bytes:
        graph_stop = "graph_bytes"
    search_started = perf_counter()
    search = _search(matcher, template, budget.search, collect, parameters)
    search_seconds = perf_counter() - search_started
    finished = search["statut"] == "exhaustif"
    serialized_started = perf_counter()
    triples = [_row_terms(row) for row in sorted(union, key=triple_order)] if budget.max_graph_bytes >= 2 else None
    serialization_seconds = perf_counter() - serialized_started
    size_matches = triples is not None and len(triples) == len(union) and len(json_bytes(triples)) - 1 == graph_bytes
    verification = {"status": "not_run"}
    verify_started = perf_counter()
    if finished and not answer_stop and not graph_stop:
        try:
            checks = verify_reference(kg.graph, template, parameters, answers, union, budget,
                                      expected_bindings=bindings)
        except TimeoutError as error:
            verification = {"status": "incomplete", "reason": str(error)}
        else:
            checks["size_matches"] = size_matches
            verification = {"status": "verified" if all(checks.values()) else "mismatch", **checks}
    verify_seconds = perf_counter() - verify_started

    def status(complete, observed):
        return "exact" if complete else "lower_bound" if observed else "unknown"

    verified = verification["status"] == "verified"
    snapshot = kg.metadata["graph_sha256"]
    return {
        **fields(kg.metadata),
        "schema_version": VERSION, "instance_id": instance_id(template, parameters, snapshot),
        "template_id": template.template_id, "graph_fingerprint": snapshot,
        "parameters": {str(v): rdf_term(term) for v, term in sorted(parameters.items())},
        "answer_variables": list(map(str, template.answer_variables)),
        "answers": [_row_terms(row) for row in sorted(answers, key=lambda row: tuple(map(term_key, row)))],
        "answer_graph": {"triples": triples, "triple_count": len(union) if triples is not None else None,
                         "exhaustive": verified, "scope": snapshot},
        "witness_index": [
            {"answer": _row_terms(answer), "assignments": [
                {"values": {str(v): rdf_term(term) for v, term in sorted(binding.items())},
                 "witness": [_row_terms(row) for row in sorted(proof, key=triple_order)]}
                for binding, proof in retained[answer]]}
            for answer in sorted(retained, key=lambda row: tuple(map(term_key, row)))
        ],
        "counts": {"answer_arity": len(template.answer_variables), "answer_tuples": len(answers),
                   "satisfying_bindings": bindings, "distinct_witnesses": len(proofs),
                   "retained_bindings": kept, "retained_distinct_witnesses": len(retained_proofs)},
        "completeness": {"search": status(finished, bindings),
                         "answers": status(finished and not answer_stop, answers),
                         "answer_graph": status(finished and not graph_stop, union),
                         "witness_index": status(finished and kept == bindings, kept)},
        "stop_reasons": {"search": search["stop_reason"], "answers": answer_stop, "answer_graph": graph_stop,
                         "witness_index": "retention_bindings" if kept < bindings else None},
        "verification": verification, "reference_complete": verified,
        "answerability": ("positive" if answers else "verified_negative") if verified else "indeterminate",
        **({"costs": {"search_seconds": max(0.0, search_seconds - graph_seconds),
                      "graph_build_seconds": graph_seconds, "graph_serialization_seconds": serialization_seconds,
                      "verification_seconds": verify_seconds,
                      "process_peak_rss_bytes": _rss_bytes()}} if measure else {}),
    }

"""Score answer tuples and proofs against the private F13 reference."""
from copy import deepcopy
from dataclasses import dataclass
from time import perf_counter

from rdflib import Graph, Variable
from rdflib.graph import ReadOnlyGraphAggregate

from ..dataset.contexts import decode_rows, encode_rows
from ..dataset.records import _rows, _term
from ..patterns.model import decode_term
from ..templates import Template
from ..templates.reference import ReferenceBudget, _oracle_bindings


@dataclass(frozen=True)
class EvaluationInput:
    question: str
    parameters: dict
    graph: Graph


def model_input(public, full_graph, *, full=False, linked=None):
    """Construct the downstream payload from the public record alone."""
    if full or "Gq" not in public:
        graph = ReadOnlyGraphAggregate([full_graph])
    else:
        graph = Graph()
        for row in decode_rows(public["Gq"]):
            graph.add(row)
    params = public["Eq"] if linked is None else linked
    return EvaluationInput(public["q"], deepcopy(params), graph)


def ratio(num, den):
    return num / den if den else None


def overlap(actual, expected):
    counts = {"overlap": len(actual & expected), "predicted": len(actual), "reference": len(expected)}
    match, predicted, reference = counts.values()
    return {**counts, "precision": ratio(match, predicted), "recall": ratio(match, reference),
            "f1": ratio(2 * match, predicted + reference)}


def linking(predicted, expected):
    for term in predicted.values():
        _term(term)
    predicted_terms = {decode_term(v) for v in predicted.values()}
    expected_terms = {decode_term(v) for v in expected.values()}
    predicted_roles = {k: decode_term(v) for k, v in predicted.items()}
    expected_roles = {k: decode_term(v) for k, v in expected.items()}
    return {"terms": overlap(predicted_terms, expected_terms), "roles": overlap(set(predicted_roles.items()),
                                                                                 set(expected_roles.items())),
            "exact": predicted_roles == expected_roles, "missing_roles": sorted(expected.keys() - predicted.keys()),
            "extra_roles": sorted(predicted.keys() - expected.keys()),
            "wrong_roles": sorted(k for k in expected.keys() & predicted.keys()
                                  if predicted_roles[k] != expected_roles[k])}


def prediction(status, answers=(), evidence=(), **details):
    return {"status": status, "answers": encode_rows(answers), "evidence": encode_rows(evidence), **details}


def score(reference, predicted, source, *, budget=None):
    """Re-execute the private native contract on source-valid predicted evidence."""
    started = perf_counter()
    status = predicted["status"]
    if status not in {"answered", "abstained", "timeout", "error", "blocked"}:
        raise ValueError("Unknown prediction status")
    answers = decode_rows(reference["Ea"])
    evidence = decode_rows(reference["Ga"])
    positive = bool(answers)
    result = {"status": status, "positive_reference": positive, "exact_match": False,
              "answerability_correct": None, "cardinality_error": None, "quadrant": None}
    if status != "answered":
        if predicted["answers"] or predicted["evidence"]:
            raise ValueError("An incomplete prediction cannot carry scored results")
        return {**result, "seconds": perf_counter() - started}
    # A wrong projection width is a scored answer error, rather than an execution failure.
    observed = set()
    for row in predicted["answers"]:
        if not isinstance(row, list) or not row:
            raise ValueError("Expected nonempty ordered tuple rows")
        for term in row:
            _term(term)
        observed.add(tuple(map(decode_term, row)))
    proposed = _rows(predicted["evidence"], 3, graph=True)
    valid = {row for row in proposed if row in source}
    reference_template = Template.from_document(reference["metadata"]["template"])
    parameters = {Variable(k): decode_term(v) for k, v in reference["Eq"].items()}
    reference_graph = Graph()
    for row in valid:
        reference_graph.add(row)
    exact = observed == answers
    exhausted = evidence <= valid if positive else None
    result.update(exact_match=exact, answerability_correct=bool(observed) == positive,
                  cardinality_error=abs(len(observed) - len(answers)), signed_cardinality_error=len(observed) - len(answers),
                  tuples=overlap(observed, answers), triples=overlap(proposed, evidence),
                  valid_triples=len(valid), invalid_triples=len(proposed - valid),
                  source_validity=ratio(len(valid), len(proposed)), exhaustive=exhausted,
                  negative_false_answer=bool(observed) if not positive else None)
    try:
        supported = {tuple(b[v] for v in reference_template.answer_variables)
                     for b in _oracle_bindings(reference_graph, reference_template, parameters,
                                               budget or ReferenceBudget(max_oracle_bindings=10_000, oracle_seconds=3))}
    except TimeoutError:
        return {**result, "support_status": "timeout", "seconds": perf_counter() - started}
    sufficient = supported == answers if positive else None
    quadrant = f"{'exact' if exact else 'incorrect'}_{'sufficient' if sufficient else 'insufficient'}" if positive else None
    return {**result, "support_status": "verified", "sufficient": sufficient, "quadrant": quadrant,
            "joint_evidence_recall": ratio(len(supported & answers), len(answers)),
            "grounded_answer_precision": ratio(len(supported & observed), len(observed)),
            "correct_grounded_precision": ratio(len(supported & observed & answers), len(observed)),
            "supported_answers": len(supported), "seconds": perf_counter() - started}

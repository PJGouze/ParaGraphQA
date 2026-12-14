"""Bounded template instantiation over local RDF, with independent export limits."""
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from time import perf_counter

from pyparsing import ParseBaseException
from rdflib import BNode, Literal, URIRef, Variable
from rdflib.plugins.sparql import prepareQuery

from ..configuration import ValidationBudget, positive_integer
from ..evidence.reconstruction import reconstruire
from ..patterns.model import rdf_term
from ..validation import Matcher, guard_accepts, instantiate, triple_order
from .capacity import count_status, select_tuples
from .compilation import UnsupportedCompilation, _sparql_term, compile_template, parameter_status
from .instance_model import instance_id, json_bytes, term_key
from .model import Template
from .validation import validate_template


@dataclass(frozen=True)
class InstantiationConfig:
    discovery: ValidationBudget = field(default_factory=ValidationBudget)
    evidence: ValidationBudget = field(default_factory=lambda: ValidationBudget(bindings=256, states=16000))
    max_templates: int = 16
    max_tuples: int = 1024
    max_instances_per_template: int = 8
    max_instances: int = 64
    max_evidence_bindings: int = 32
    max_artifact_bytes: int = 4_000_000
    strategy: str = "deterministic"
    seed: int = 0

    def __post_init__(self):
        if not all(isinstance(b, ValidationBudget) for b in (self.discovery, self.evidence)):
            raise ValueError("Expected ValidationBudget objects")
        for key in ("max_templates", "max_tuples", "max_instances_per_template", "max_instances",
                    "max_evidence_bindings", "max_artifact_bytes"):
            positive_integer(getattr(self, key), key)
        if self.strategy not in {"deterministic", "sample_distinct"} or type(self.seed) is not int:
            raise ValueError("Invalid tuple strategy or seed")


class _TupleLimit(Exception):
    pass


def _graph_matcher(kg, matcher):
    if matcher is None:
        return Matcher(kg.graph)
    if matcher.graph is not kg.graph:
        raise ValueError("The matcher belongs to a different graph")
    return matcher


def _search(matcher, template, budget, collect, parameters=None):
    assigned = {} if parameters is None else parameters
    # Pin parameters in the triple indexes. Restore them for guards, proofs and output.
    triples = tuple(sorted(set(instantiate(template.triples, assigned)), key=triple_order))
    return matcher.count(
        triples, limit=budget.bindings, states=budget.states, seconds=budget.seconds, ordered=True,
        accept=lambda row: all(guard_accepts(g, (row | assigned)[g.variable]) for g in template.guards),
        collect=lambda row, proof: collect(row | assigned, proof),
    )[1]


def discover_parameters(kg, template, config=None, *, matcher=None):
    """Return exact tuples or the observed prefix, plus answer sets for capacity testing."""
    config = config or InstantiationConfig()
    matcher = _graph_matcher(kg, matcher)
    variables = tuple(sorted(template.parameter_variables))
    tuples = {}
    bindings = 0
    start = perf_counter()

    def collect(binding, _proof):
        nonlocal bindings
        key = tuple(binding[v] for v in variables)
        if key not in tuples:
            if len(tuples) == config.max_tuples:
                raise _TupleLimit
            tuples[key] = set()
        tuples[key].add(_answer_key(template, binding))
        bindings += 1

    try:
        metrics = _search(matcher, template, config.discovery, collect)
    except _TupleLimit:
        exhaustive, reason, states = False, "parameter_tuples", None
    else:
        exhaustive, reason, states = metrics["statut"] == "exhaustif", metrics["stop_reason"], metrics["etats"]
    return {"variables": variables, "tuples": tuples, "exhaustive": exhaustive, "stop_reason": reason,
            "states": states, "bindings_observed": bindings, "seconds": perf_counter() - start,
            "formal": count_status(len(tuples), exhaustive or (not variables and bool(tuples)))}


@lru_cache(maxsize=1024)
def _term_portability(term):
    if isinstance(term, BNode):
        return "graph_local_bnode"
    try:
        parameter_status(term)
        serialized = _sparql_term(term)
        query = prepareQuery("SELECT ?x WHERE { VALUES (?x) { (" + serialized + ") } }")
        parsed = query.algebra.p.p.p.res[0][Variable("x")]
        if parsed != term:
            return "unsupported_rdf_serialization"
    except (ValueError, TypeError, ParseBaseException):
        return "unsupported_rdf_serialization"
    return "portable"


def _compile(template, parameters, template_status):
    term_status = {str(v): _term_portability(t) for v, t in parameters.items()}
    if template_status != "supported":
        return template_status, None, term_status, None
    if any(s != "portable" for s in term_status.values()):
        return "unsupported_parameters", None, term_status, None
    try:
        compiled = compile_template(template, parameters)
    except (UnsupportedCompilation, ValueError) as error:
        return "unsupported_parameters", None, term_status, str(error)
    return "supported", compiled, term_status, None


def _answer_key(template, binding):
    values = tuple(binding[v] for v in template.answer_variables)
    return values if template.multivariable else values[0]


def _answer_order(answer):
    return tuple(map(term_key, answer)) if isinstance(answer, tuple) else (term_key(answer),)


def _encode_answer(answer):
    return list(map(rdf_term, answer)) if isinstance(answer, tuple) else rdf_term(answer)


def _portability(term_status, compilation, answers, exhaustive):
    flags = {status for answer in answers for status in _answer_statuses(answer)}
    presence = any(all(status == "portable" for status in _answer_statuses(answer)) for answer in answers)
    nonportable = bool(flags - {"portable"})
    if compilation not in {"supported", "error"}:
        profile, reason = "ineligible", compilation
    elif nonportable:
        profile, reason = "ineligible", "nonportable_answer_observed"
    elif compilation == "error":
        profile, reason = "unknown", "sparql_replay_error"
    elif not exhaustive:
        profile, reason = "unknown", "incomplete_answers"
    elif not answers:
        profile, reason = "ineligible", "no_answer"
    else:
        profile, reason = "eligible", "complete_portable_answers"
    return {"parameters": term_status, "parameters_portable": all(v == "portable" for v in term_status.values()),
            "has_portable_answer": presence if presence or exhaustive else None,
            "has_nonportable_answer": nonportable if nonportable or exhaustive else None,
            "answers": [_portability_row(answer) for answer in sorted(answers, key=_answer_order)],
            "profile": profile, "reason": reason}


def _answer_statuses(answer):
    return tuple(map(_term_portability, answer)) if isinstance(answer, tuple) else (_term_portability(answer),)


def _portability_row(answer):
    statuses = _answer_statuses(answer)
    if isinstance(answer, tuple):
        return {"tuple": _encode_answer(answer), "column_statuses": list(statuses)}
    return {"term": rdf_term(answer), "status": statuses[0]}


def _proof_rows(proof):
    return [[rdf_term(t) for t in triple] for triple in sorted(proof, key=triple_order)]


def instantiate_parameter(kg, template, parameters, config=None, *, matcher=None, expected_witness=False,
                          _prepared=None):
    """Compute one binding group, replay supported queries, and retain evidence by answer."""
    if set(parameters) != set(template.parameter_variables) or any(
            not isinstance(term, (URIRef, Literal, BNode)) for term in parameters.values()):
        raise ValueError("Bind exactly the declared parameters to concrete RDF terms")
    config = config or InstantiationConfig()
    matcher = _graph_matcher(kg, matcher)
    graph_id = kg.metadata["graph_sha256"]
    variables = sorted(template.answer_variables + template.parameter_variables + template.existential_variables)
    groups = defaultdict(list)

    def collect(binding, proof):
        groups[_answer_key(template, binding)].append((binding, proof))

    searched = _search(matcher, template, config.evidence, collect, parameters)
    exact = searched["statut"] == "exhaustif"
    compilation, compiled, term_status, error = _prepared or _compile(
        template, parameters, validate_template(template)["compilation"])
    validation = ("verified_internal" if groups else "no_solution" if exact else "unknown")
    if expected_witness and not groups:
        if exact:
            validation, error = "error", "A discovered witness has no solution under its own parameters"
        else:
            error = "No answer was reached before the per-parameter search stopped"
    if compiled is not None and exact:
        try:
            evidence = reconstruire(kg.graph, compiled.evidence_query)["solutions"]
            expected = Counter(tuple(binding[v] for v in variables)
                               for rows in groups.values() for binding, _ in rows)
            returned = Counter(tuple(binding[v] for v in variables) for binding, _ in evidence)
            projected = Counter(tuple(row) if template.multivariable else row[0]
                                for row in kg.graph.query(compiled.answer_query))
            expected_projection = Counter({term: 1 if template.multivariable else len(rows)
                                           for term, rows in groups.items()})
            expected_proofs = {(tuple(binding[v] for v in variables), proof)
                               for rows in groups.values() for binding, proof in rows}
            returned_proofs = {(tuple(binding[v] for v in variables), frozenset(proof))
                               for binding, proof in evidence}
            if (expected != returned or expected_proofs != returned_proofs or
                    projected != expected_projection):
                raise ValueError("Local SPARQL projections disagree with internal bindings")
            validation = "verified" if groups else validation
        except (ValueError, TypeError, KeyError, ParseBaseException) as exc:
            validation, error = "error", str(exc)
    evidence_left = config.max_evidence_bindings
    seen_proofs = set()
    union = set()
    evidence_groups = []
    answers = sorted(groups, key=_answer_order)
    for term in answers:
        rows = sorted(groups[term], key=lambda item: tuple(term_key(item[0][v]) for v in variables))
        proofs = {proof for _, proof in rows}
        seen_proofs.update(proofs)
        for proof in proofs:
            union.update(proof)
        kept = rows[:evidence_left]
        evidence_left -= len(kept)
        proof_ids = {}
        bindings = []
        for binding, proof in kept:
            if proof not in proof_ids:
                proof_ids[proof] = len(proof_ids)
            bindings.append({"values": {str(v): rdf_term(binding[v]) for v in variables},
                             "proof_index": proof_ids[proof]})
        evidence_groups.append({
            "answer": _encode_answer(term), "bindings": bindings, "proofs": [_proof_rows(p) for p in proof_ids],
            "binding_count": len(rows), "distinct_proof_count": len(proofs),
        })
    binding_count = sum(map(len, groups.values()))
    export_complete = binding_count <= config.max_evidence_bindings
    counts = Counter(len(p) for p in seen_proofs)
    portability = _portability(term_status, "error" if validation == "error" else compilation, answers, exact)
    status = "exact" if exact else "lower_bound" if groups else "unknown"
    return {
        "schema_version": template.schema_version, "instance_id": instance_id(template, parameters, graph_id),
        "template_id": template.template_id, "graph_fingerprint": graph_id,
        **{key: val for key, val in template.pattern.ids(lexical_tiebreak=True).items()
           if key in {"structural_pattern_id", "semantic_pattern_id"}},
        **(template.pattern.topology_ids() if template.multivariable else {}),
        "parameters": {str(v): rdf_term(t) for v, t in sorted(parameters.items())},
        **({"answer_variables": list(map(str, template.answer_variables))}
           if template.multivariable else {"answer_variable": str(template.answer_variables[0])}),
        "answers": [_encode_answer(term) for term in answers],
        "answer_cardinality": len(answers), "answer_rows_before_deduplication": binding_count,
        "evidence_by_answer": evidence_groups, "evidence_binding_count": binding_count,
        "distinct_evidence_count": len(seen_proofs), "proof_size_histogram": {str(k): v for k, v in sorted(counts.items())},
        "proof_union_triple_count": len(union), "evidence_bindings_exported": config.max_evidence_bindings - evidence_left,
        "answer_query": compiled.answer_query if compiled else None,
        "evidence_query": compiled.evidence_query if compiled else None,
        "validation_status": validation, "compilation_status": compilation, "error": error,
        "portability_status": portability,
        "completeness_status": {"answers": status, "evidence_search": status,
                                "evidence_export": "exact" if export_complete and exact else
                                "lower_bound" if groups else "unknown",
                                "sparql_replay": "error" if validation == "error" else "unsupported" if not compiled
                                else "exact" if exact else "unknown", "stop_reason": searched["stop_reason"]},
        "provenance": {"template": template.provenance, "parameter_origin": "discovery" if expected_witness else "caller"},
    }


def instantiate_template(kg, template, config=None, *, matcher=None, emit_limit=None, byte_limit=None):
    """Measure one template and materialize a bounded subset of observed tuples."""
    config = config or InstantiationConfig()
    matcher = _graph_matcher(kg, matcher)
    discovered = discover_parameters(kg, template, config, matcher=matcher)
    keys = sorted(discovered["tuples"], key=lambda value: tuple(map(term_key, value)))
    count_limit = min(config.max_instances_per_template, config.max_instances,
                      config.max_instances if emit_limit is None else emit_limit)
    byte_limit = config.max_artifact_bytes if byte_limit is None else min(config.max_artifact_bytes, byte_limit)
    selected = set(select_tuples(keys, count_limit, config.strategy, config.seed))
    template_status = validate_template(template)["compilation"]
    instances, decisions, reasons, ids = [], Counter(), Counter(), set()
    size = 0
    export_skipped = 0
    for key in keys:
        parameters = dict(zip(discovered["variables"], key))
        ids.add(instance_id(template, parameters, kg.metadata["graph_sha256"]))
        prepared = _compile(template, parameters, template_status)
        profile = _portability(prepared[2], prepared[0], discovered["tuples"][key], discovered["exhaustive"])
        if key in selected:
            document = instantiate_parameter(kg, template, parameters, config, matcher=matcher,
                                             expected_witness=True, _prepared=prepared)
            actual = document["portability_status"]
            # A complete discovery is stronger than a smaller per-instance evidence budget.
            if profile["profile"] == "unknown" or actual["profile"] != "unknown" or document["validation_status"] == "error":
                profile = actual
            document["completeness_status"]["parameter_discovery"] = discovered["formal"]["status"]
            length = len(json_bytes(document))
            if size + length <= byte_limit:
                size += length
                instances.append(document)
            else:
                export_skipped += 1
        decisions[profile["profile"]] += 1
        reasons[profile["reason"]] += 1
    exact_portable = (template_status != "supported" or
                      (discovered["formal"]["status"] == "exact" and not decisions["unknown"]))
    return {
        "template_id": template.template_id, "graph_fingerprint": kg.metadata["graph_sha256"],
        "parameter_variables": list(map(str, discovered["variables"])), "compilation_status": template_status,
        "formal": discovered["formal"], "portable": count_status(decisions["eligible"], exact_portable),
        "symmetry_reduced_formal": count_status(len(ids), discovered["formal"]["status"] == "exact"),
        "tuples_observed": len(keys), "portable_decisions": dict(decisions), "portability_reasons": dict(reasons),
        "discovery": {key: discovered[key] for key in ("exhaustive", "stop_reason", "states",
                                                       "bindings_observed")},
        "strategy": config.strategy, "selection_population": "exact" if discovered["exhaustive"] else "observed_prefix",
        "instances_attempted": len(selected), "instances": instances, "instance_payload_bytes": size,
        "excluded_by_instance_limit": len(keys) - len(selected), "excluded_by_byte_limit": export_skipped,
        "configuration": asdict(config),
    }


def instantiate_catalogue(kg, catalogue, identifiers=None, config=None):
    """Yield results incrementally with shared graph indexing and global output limits."""
    config = config or InstantiationConfig()
    if kg.metadata["graph_sha256"] != catalogue.document["graph_sha256"]:
        raise ValueError("Graph fingerprint differs from the template catalogue")
    requested = None if identifiers is None else set(identifiers)
    available = {entry["template"]["template_id"] for entry in catalogue.document["templates"]}
    if requested is not None and not requested <= available:
        raise ValueError("Unknown template identifier")
    matcher = Matcher(kg.graph)
    left, bytes_left, examined = config.max_instances, config.max_artifact_bytes, 0
    for entry in catalogue.document["templates"]:
        doc = entry["template"]
        if requested is not None and doc["template_id"] not in requested:
            continue
        if examined >= config.max_templates:
            break
        result = instantiate_template(kg, Template.from_document(doc), config, matcher=matcher,
                                      emit_limit=left, byte_limit=bytes_left)
        examined += 1
        left -= len(result["instances"])
        bytes_left -= result["instance_payload_bytes"]
        yield result

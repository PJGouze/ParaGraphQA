"""Check exported bindings against a local conjunctive contract and its witness."""

from collections import Counter

from pyparsing import ParseBaseException
from rdflib import Variable

from ..evidence.reconstruction import FragmentNonPrisEnCharge
from ..patterns.model import decode_term
from ..templates.instance_model import answer_columns, answer_terms
from .complexity import contract
from .models import missing, result


def _matches(pattern, triple, binding):
    extended = binding.copy()
    for term, actual in zip(pattern, triple):
        if isinstance(term, Variable):
            if extended.setdefault(term, actual) != actual:
                return None
        elif term != actual:
            return None
    return extended


def _seeds(tables, fixed):
    seeds = [fixed]
    for table in tables:
        seeds = [seed | values for seed in seeds for row in table
                 if all(key not in seed or seed[key] == value for key, value in row.items() if value != "UNDEF")
                 for values in [{key: value for key, value in row.items() if value != "UNDEF"}]]
    return seeds


def _ground(triples, binding):
    return {tuple(binding.get(term) if isinstance(term, Variable) else term for term in triple)
            for triple in triples}


def _solutions(patterns, witness, binding):
    if not patterns:
        yield binding
        return
    for triple in witness:
        extended = _matches(patterns[0], triple, binding)
        if extended is not None:
            yield from _solutions(patterns[1:], witness, extended)


def _check(graph, triples, tables, roots, params, answer, witness, binding):
    if any(triple not in graph for triple in witness):
        return "triple_outside_snapshot"
    if isinstance(roots, Variable):
        roots, answer = (roots,), (answer,)
    if len(roots) != len(answer):
        return "answer_or_input_mismatch"
    projected = dict(zip(roots, answer))
    if any(v in params and params[v] != term for v, term in projected.items()):
        return "answer_or_input_mismatch"
    fixed = params | projected
    seeds = _seeds(tables, fixed)
    if not seeds:
        return "input_table_mismatch"
    grounded = _ground(triples, binding)
    if any(all(binding.get(k) == v for k, v in seed.items()) for seed in seeds) and grounded <= witness:
        return "pass" if grounded == witness else "pass_with_surplus"
    for seed in seeds:
        alternate = next(_solutions(triples, witness, seed), None)
        if alternate is not None:
            return "pass_alternate" if _ground(triples, alternate) == witness else "pass_alternate_with_surplus"
    if any(all(any(_matches(pattern, triple, seed) is not None for triple in witness)
               for pattern in triples) for seed in seeds):
        return "incorrect_join"
    return "missing_branch"

def witnesses(kg, rows):
    groups = {}
    outcomes = Counter()
    unassessed = Counter()
    missing_annotations = 0
    for row in rows:
        identity = row["instance_id"]
        if "evidence_by_answer" not in row:
            missing_annotations += 1
            continue
        search = row.get("completeness_status", {}).get("evidence_search")
        status = search if search in ("exact", "lower_bound") else "unknown"
        groups[identity] = [{
            "answer": group["answer"],
            "bindings": result(status, group.get("binding_count")) if status != "unknown"
            and group.get("binding_count") is not None else missing("Binding count unavailable."),
            "distinct_witnesses": result(status, group.get("distinct_proof_count")) if status != "unknown"
            and group.get("distinct_proof_count") is not None else missing("Witness count unavailable."),
        } for group in row["evidence_by_answer"]]
        exported = sum(len(group["proofs"]) for group in row["evidence_by_answer"])
        if not exported:
            continue
        if not row.get("answer_query") or "parameters" not in row or not (row.get("answer_variable") or row.get("answer_variables")):
            reason = "out_of_fragment" if row.get("compilation_status") == "unsupported" else "missing_query_or_grounding"
            unassessed[reason] += exported
            continue
        try:
            triples, tables, projection = contract(row["answer_query"], distinct="answer_variables" in row)
        except (FragmentNonPrisEnCharge, ParseBaseException):
            unassessed["out_of_fragment"] += exported
            continue
        roots = list(map(Variable, answer_columns(row)))
        if projection != roots:
            unassessed["projection_mismatch"] += exported
            continue
        params = {Variable(key): decode_term(value) for key, value in row["parameters"].items()}
        for group in row["evidence_by_answer"]:
            answer = answer_terms(group["answer"])
            witness_outcomes = [set() for _ in group["proofs"]]
            for annotated in group["bindings"]:
                index = annotated["proof_index"]
                if type(index) is not int or not 0 <= index < len(group["proofs"]):
                    raise ValueError("Invalid proof index")
                graph = {tuple(map(decode_term, triple)) for triple in group["proofs"][index]}
                binding = {Variable(key): decode_term(value) for key, value in annotated["values"].items()}
                outcome = _check(kg, triples, tables, roots, params, answer, graph, binding)
                witness_outcomes[index].add(outcome)
            for observed in witness_outcomes:
                if not observed:
                    unassessed["proof_without_binding"] += 1
                else:
                    successful = ("pass", "pass_alternate", "pass_with_surplus", "pass_alternate_with_surplus")
                    label = next((key for key in successful if key in observed), "|".join(sorted(observed)))
                    outcomes[label] += 1
    n = sum(outcomes.values())
    passed = sum(count for key, count in outcomes.items() if key.startswith("pass"))
    rate = result("exact", passed / n, denominator=n) if n else result("not_applicable", denominator=0)
    assessed_rate = rate
    if unassessed or missing_annotations:
        rate = missing("Some exported witness annotations could not be assessed.")
    return result("exact" if n and not unassessed and not missing_annotations else "unknown", {
        "per_answer": groups, "joint_pass_rate_on_exported_witnesses": rate,
        "witness_outcomes": dict(outcomes), "unassessed": dict(unassessed),
        "assessed_witnesses": n, "joint_pass_rate_on_assessed_witnesses": assessed_rate, "missing_evidence_annotations": missing_annotations,
        "exports_by_instance": {
            row["instance_id"]: {
                "status": row.get("completeness_status", {}).get("evidence_export", "unknown"),
                "exported_bindings": row.get("evidence_bindings_exported"),
            } for row in rows
        },
    })

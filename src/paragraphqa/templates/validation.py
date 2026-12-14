"""Formal checks and graph-dependent witness validation are separate."""
from ..validation import Matcher, validate_witness
from .compilation import UnsupportedCompilation, check_parameters, compile_template, parameter_status
from .model import guard_key


def validate_template(template, source=None):
    """Report compatibility with an optional source in the same variable namespace."""
    source_status = "not_checked"
    if source is not None:
        matches = (
            set(source.triples) == set(template.pattern.triples)
            and set(source.types) <= set(template.pattern.types)
            and set(map(guard_key, source.guards)) <= set(map(guard_key, template.guards))
        )
        source_status = "compatible" if matches else "incompatible"
    try:
        compile_template(template)
    except UnsupportedCompilation:
        compilation = "internal_only_guards" if template.guards else "unsupported_rdf_serialization"
    else:
        compilation = "supported"
    return {"formal": "valid", "partition": "valid", "constraints": "valid",
            "source_pattern": source_status, "compilation": compilation,
            "witness": "not_evaluated", "linguistic": "not_evaluated"}


def check_witness(kg, template, binding, parameters=None):
    """Validate a concrete witness, including nonportable graph-local bindings."""
    from dataclasses import replace

    required = set(template.answer_variables + template.parameter_variables + template.existential_variables)
    if set(binding) != required:
        raise ValueError("A complete witness must bind exactly the template variables")
    for term in binding.values():
        parameter_status(term)
    if parameters is not None:
        check_parameters(template, parameters)
        if any(binding[v] != term for v, term in parameters.items()):
            return {"status": "invalid", "triples": (), "reason": "witness disagrees with parameters"}
    return validate_witness(kg, replace(template.pattern, guards=template.guards), binding)


def find_witness(kg, template, parameters, budget=None):
    """Bounded internal witness search, also for guards and graph-local BNodes."""
    from ..configuration import ValidationBudget
    from ..validation import guard_accepts

    check_parameters(template, parameters)
    budget = budget or ValidationBudget()

    def accepts(binding):
        return (all(binding[v] == term for v, term in parameters.items())
                and all(guard_accepts(g, binding[g.variable]) for g in template.guards))

    witness, metrics = Matcher(kg.graph).count(
        template.triples, limit=budget.bindings, states=budget.states, seconds=budget.seconds,
        accept=accepts, ordered=True,
    )
    if witness is not None:
        validation = check_witness(kg, template, witness, parameters)
        status = validation["status"]
        proof = validation["triples"]
    else:
        status = "no_solution" if metrics["statut"] == "exhaustif" else "unknown"
        proof = ()
    return {"status": status, "binding": witness, "triples": proof, "metrics": metrics,
            "graph_sha256": kg.metadata.get("graph_sha256")}

"""Deterministic, bounded enumeration of explicit formal roles."""
from collections import Counter
from dataclasses import dataclass, field
from itertools import combinations, islice
from math import comb

from rdflib import Variable

from ..patterns.canonicalization import canonical
from ..patterns.model import classify, decode_term
from .model import Template
from .compilation import parameter_status
from .ranking import DEFAULT_WEIGHTS, preference
from .validation import validate_template

POLICIES = ("exhaustive_bounded", "anchored", "ranked")


@dataclass(frozen=True)
class RoleConfig:
    policy: str = "exhaustive_bounded"
    include_global: bool = True
    max_patterns: int = 256
    max_assignments: int = 4096
    max_per_pattern: int = 16
    max_parameters: int = 3
    max_templates: int = 512
    weights: dict = field(default_factory=lambda: DEFAULT_WEIGHTS.copy())

    multivariable: bool = False

    def __post_init__(self):
        if type(self.multivariable) is not bool or self.multivariable and self.policy != "exhaustive_bounded":
            raise ValueError("Multivariable enumeration requires exhaustive_bounded policy")
        if self.policy not in POLICIES or type(self.include_global) is not bool:
            raise ValueError("Invalid policy or include_global flag")
        for key in ("max_patterns", "max_assignments", "max_per_pattern", "max_parameters", "max_templates"):
            value = getattr(self, key)
            if type(value) is not int or value < (0 if key == "max_parameters" else 1):
                raise ValueError(f"Invalid budget: {key}")
        if not isinstance(self.weights, dict) or set(self.weights) - DEFAULT_WEIGHTS.keys():
            raise ValueError("Unknown ranking weight")
        weights = DEFAULT_WEIGHTS | self.weights
        if any(type(v) is not int or v < 0 for v in weights.values()):
            raise ValueError("Ranking weights must be nonnegative integers")
        object.__setattr__(self, "weights", weights)


def orientation_counts(n, config):
    if n == 0:
        return 0, 0
    if config.multivariable:
        return 3 ** n - 2 ** n, sum(
            comb(n, k) * (2 ** (n - k) - 1)
            for k in range(0 if config.include_global else 1, min(n - 1, config.max_parameters) + 1)
        )
    raw = n * 2 ** (n - 1)
    eligible = n * sum(comb(n - 1, k) for k in range(0 if config.include_global else 1,
                                                  min(n - 1, config.max_parameters) + 1))
    return raw, eligible


def variable_profiles(pattern, evidence=(), observed=None, support_status="unknown"):
    """Profile witnessed terms separately from support and formal restrictions."""
    observed = observed or {}
    triples = tuple(pattern.triples)
    variables = sorted({t for row in (*triples, *pattern.types) for t in row if isinstance(t, Variable)})
    profiles = {}
    for variable in variables:
        name = str(variable)
        out = [o for s, _, o in triples if s == variable]
        inc = [s for s, _, o in triples if o == variable]
        neighbours = set(out + inc) - {variable}
        bindings = [row["binding"][name] for row in evidence if name in row["binding"]]
        annotation = observed.get(name, {})
        matching = annotation.get("term") in bindings
        labels = annotation.get("labels", []) if matching else []
        portability = []
        for binding in bindings:
            try:
                portability.append(parameter_status(decode_term(binding)) == "portable-rdf-term")
            except ValueError:
                portability.append(False)
        is_lexical = (matching and annotation["term"]["kind"] == "iri" and
                      any(label["value"].strip() for label in labels)) or any(
            term["kind"] == "literal" and term["value"].strip() for term in bindings)
        # Missing annotations for portable IRIs are unknown unless the source
        # supplies a matching profile or the term's lexical form is intrinsic.
        lexical_checked = any(
            (term["kind"] == "iri" and matching and term == annotation["term"]) or
            term["kind"] == "literal" for term in bindings)
        profiles[name] = {
            "in_degree": len(inc), "out_degree": len(out), "neighbors": len(neighbours),
            "position": "central" if len(neighbours) >= 2 else "terminal" if neighbours else "isolated_or_loop",
            "multiple_branches": len(neighbours) >= 2,
            "shared_occurrences": len(out) + len(inc) + sum(s == variable for s, _, _ in pattern.types),
            "observed_types": sorted(set(annotation.get("observed_types", []))) if matching else [],
            "explicit_types": sorted({str(o) for s, _, o in pattern.types if s == variable}),
            "observed_kinds": sorted({term["kind"] for term in bindings}),
            "datatypes": sorted({term["datatype"] for term in bindings if "datatype" in term}),
            "languages": sorted({term["language"] for term in bindings if "language" in term}),
            "labels": labels, "lexical_observed": bool(is_lexical) if lexical_checked else None,
            "portable_observed": any(portability) if portability else None,
            "portability": ("unknown" if not portability else "portable_and_local_observed"
                            if any(portability) and any(t["kind"] == "bnode" for t in bindings)
                            else "portable_observed" if any(portability)
                            else "graph_local_observed" if all(t["kind"] == "bnode" for t in bindings)
                            else "no_portable_value_observed"),
            "observations": {"binding_samples": len(bindings), "annotated_sample": matching,
                             "coverage": "witness_sample" if bindings else "unknown",
                             "catalogue_support_status": support_status},
        }
    return profiles


@dataclass
class Orientation:
    template: Template
    identifier: str
    decision: str
    portability: dict
    ranking: dict | None
    compilation: str
    multiplicity: int = 1
    multivariable_mode: bool = False

    def diagnostic(self):
        return {
            "template_id": self.identifier,
            **({"answer_variables": list(map(str, self.template.answer_variables)),
                "formal": "valid", "witness": "not_evaluated"}
               if self.multivariable_mode else {"answer": str(self.template.answer_variables[0])}),
            "parameters": list(map(str, self.template.parameter_variables)),
            "existentials": list(map(str, self.template.existential_variables)),
            "decision": self.decision, "compilation": self.compilation, "portability": self.portability,
            "ranking": self.ranking, "multiplicity": self.multiplicity,
        }


def _assignments(variables, config):
    for n_parameters in range(0 if config.include_global else 1, min(len(variables) - 1, config.max_parameters) + 1):
        for size in range(1, len(variables) - n_parameters + 1 if config.multivariable else 2):
            for answers in combinations(variables, size):
                other = tuple(v for v in variables if v not in answers)
                for parameters in combinations(other, n_parameters):
                    yield answers, parameters, tuple(v for v in other if v not in parameters)


def enumerate_orientations(pattern, config=None, *, evidence=(), observed=None, support_status="unknown",
                           type_provenance=(), guard_provenance=(), constraints=(), raw=False,
                           assignment_budget=None):
    """Return one bounded result for a motif. Raw diagnostics include equivalent routes."""
    config = config or RoleConfig()
    profiles = variable_profiles(pattern, evidence, observed, support_status)
    theoretical, eligible = orientation_counts(len(profiles), config)
    if assignment_budget is not None and (type(assignment_budget) is not int or assignment_budget < 0):
        raise ValueError("The remaining assignment budget must be a nonnegative integer")
    limit = config.max_assignments if assignment_budget is None else min(config.max_assignments, assignment_budget)
    _, canonical_names = canonical((*pattern.triples, *pattern.types),
                                   guards=[(g.variable, g.key) for g in (*pattern.guards, *(c.guard for c in constraints))],
                                   with_mapping=True, lexical_tiebreak=True)
    variables = sorted(canonical_names, key=canonical_names.get)
    unique = {}
    raw_rows = []
    stats = Counter(theoretical=theoretical, eligible=eligible, examined=0, invalid=0)
    compilation = None
    for answers, parameters, existentials in islice(_assignments(variables, config), limit):
        stats["examined"] += 1
        try:
            template = Template(pattern, answers, parameters, existentials,
                                constraints, type_provenance, guard_provenance)
        except ValueError as exc:
            stats["invalid"] += 1
            if raw:
                raw_rows.append({**({"answer_variables": list(map(str, answers))} if config.multivariable
                              else {"answer": str(answers[0])}), "parameters": list(map(str, parameters)),
                                 "decision": "invalid", "reason": str(exc)})
            continue
        if compilation is None:
            compilation = validate_template(template)["compilation"]
        answer_name, param_names = str(answers[0]), tuple(map(str, parameters))
        anchor = any(profiles[v]["portable_observed"] and profiles[v]["lexical_observed"]
                     for v in param_names)
        same_witness = any(all(v in row["binding"] and row["binding"][v]["kind"] in {"iri", "literal"}
                               for v in param_names) for row in evidence) if param_names and evidence else None
        decision = ("incompatible" if compilation != "supported" else
                    "no_sampled_anchor" if config.policy == "anchored" and not anchor else "compatible")
        ranking = preference(profiles, answer_name, param_names, config.weights) if config.policy == "ranked" else None
        candidate = Orientation(template, template.template_id, decision, {
            **({"answer_columns": {str(v): profiles[str(v)]["portability"] for v in template.answer_variables}}
               if config.multivariable else {"answer": profiles[answer_name]["portability"]}),
            "parameters": {v: profiles[v]["portability"] for v in param_names},
            "sampled_anchor": anchor, "joint_portable_kinds_observed": same_witness,
            "linguistic_feasibility": "not_evaluated",
        }, ranking, compilation, multivariable_mode=config.multivariable)
        if raw:
            raw_rows.append(candidate.diagnostic())
        previous = unique.get(candidate.identifier)
        if previous is not None:
            candidate.multiplicity = previous.multiplicity + 1
            if candidate_key(candidate) >= candidate_key(previous):
                previous.multiplicity += 1
                continue
        unique[candidate.identifier] = candidate
    candidates = list(unique.values())
    compatible = sorted((c for c in candidates if c.decision == "compatible"), key=candidate_key)
    selected = compatible[:config.max_per_pattern]
    selected_ids = {c.identifier for c in selected}
    for candidate in compatible:
        candidate.decision = "selected" if candidate.identifier in selected_ids else "per_pattern_limit"
    stats.update(canonical=len(unique), duplicates=stats["examined"] - stats["invalid"] - len(unique),
                 compatible=sum(c.compilation == "supported" for c in candidates),
                 policy_eligible=len(compatible), selected=len(selected), unexamined=eligible - stats["examined"])
    return {"profiles": profiles, "candidates": candidates, "selected": selected, "raw": raw_rows,
            "statistics": dict(stats), "family": classify(pattern.triples)["family"]}


def candidate_key(candidate):
    score = candidate.ranking["score"] if candidate.ranking is not None else None
    return (candidate.decision not in {"compatible", "selected"},
            -(score if score is not None else -1), candidate.identifier)

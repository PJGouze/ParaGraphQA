"""Finite, replayable parameter substitutions with snapshot-relative verification."""
from dataclasses import dataclass
from itertools import chain, combinations, islice, product
from random import Random

from rdflib import Variable

from ..snapshot_identity import fields
from ..configuration import positive_integer
from ..patterns.model import rdf_term
from ..validation import guard_accepts
from .compilation import check_parameters
from .instance_model import instance_id, term_key
from .reference import ReferenceBudget, VERSION, instantiate_reference
from .instantiation import _graph_matcher

POLICY_VERSION = "parameter-substitution-v1"


@dataclass(frozen=True)
class NegativePolicy:
    replaceable: tuple[str, ...] | None = None
    max_substitutions: int = 1
    max_candidates_per_parent: int = 32
    max_candidates: int = 128
    seed: int = 0

    def __post_init__(self):
        for key in ("max_substitutions", "max_candidates_per_parent", "max_candidates"):
            positive_integer(getattr(self, key), key)
        if type(self.seed) is not int:
            raise ValueError("Expected integer seed")
        if self.replaceable is not None:
            if (not isinstance(self.replaceable, (tuple, list))
                    or any(not isinstance(name, str) for name in self.replaceable)
                    or len(set(self.replaceable)) != len(self.replaceable)):
                raise ValueError("Replaceable parameters must be distinct variable names")
            object.__setattr__(self, "replaceable", tuple(self.replaceable))


def role_universe(graph, template, variable):
    """Intersect observed per-occurrence terms and explicit unary constraints."""
    occurrences = []
    for pattern in template.triples:
        positions = [index for index, term in enumerate(pattern) if term == variable]
        if not positions:
            continue
        fixed = tuple(None if isinstance(term, Variable) else term for term in pattern)
        occurrences.append({row[positions[0]] for row in graph.triples(fixed)
                            if all(row[index] == row[positions[0]] for index in positions)})
    guards = [guard for guard in template.guards if guard.variable == variable]
    return {term for term in set.intersection(*occurrences) if all(guard_accepts(g, term) for g in guards)}


def _perturbations(parameters, roles, pools, max_substitutions):
    for count in range(1, min(len(roles), max_substitutions) + 1):
        for changed in combinations(roles, count):
            for values in product(*(tuple(term for term in pools[v] if term != parameters[v]) for v in changed)):
                yield dict(zip(changed, values))


def generate_negatives(kg, template, parents, policy=None, budget=None, *, universe=None, measure=False,
                       joint_observations=None, screening_limit=256):
    """Audit every attempted substitution, including rejections and duplicates.

    The caller may narrow or explicitly specify each finite role pool. Explicit
    values outside the observed role universe are recorded as incompatible.
    """
    policy = policy or NegativePolicy()
    budget = budget or ReferenceBudget()
    positive_integer(screening_limit, "screening_limit")
    columns = tuple(sorted(template.parameter_variables))
    screens = 0
    snapshot = kg.metadata["graph_sha256"]
    parameters = set(template.parameter_variables)
    roles = tuple(sorted(parameters if policy.replaceable is None else map(Variable, policy.replaceable)))
    if not set(roles) <= parameters:
        raise ValueError("A replaceable variable must be a declared input")
    if universe is not None and not set(universe) <= set(roles):
        raise ValueError("A substitution pool must target a replaceable input")
    matcher = _graph_matcher(kg, None)
    eligible = {v: role_universe(kg.graph, template, v) for v in roles}
    random = Random(policy.seed)
    pools = {}
    for variable in roles:
        terms = set(universe[variable]) if universe is not None and variable in universe else eligible[variable]
        for term in terms:
            check_parameters(template, {v: term for v in parameters})
        pool = sorted(terms, key=term_key)
        random.shuffle(pool)
        pools[variable] = pool

    verified_parents, rejected_parents, records = [], [], []
    # Exclude original positive IDs from the new candidate population.
    positive_ids, seen_parents = set(), set()
    for parent in parents:
        parent = dict(parent)
        check_parameters(template, parent)
        identity = instance_id(template, parent, snapshot)
        if identity in seen_parents:
            continue
        seen_parents.add(identity)
        reference = instantiate_reference(kg, template, parent, budget, matcher=matcher, measure=measure)
        if reference["answerability"] == "positive":
            verified_parents.append((parent, reference))
            positive_ids.add(identity)
        else:
            rejected_parents.append(reference)

    seen, stops = set(), set()
    for parent, reference in verified_parents:
        identity = reference["instance_id"]
        perturbations = _perturbations(parent, roles, pools, policy.max_substitutions)
        if joint_observations is not None:
            prefix = list(islice(perturbations, screening_limit))
            screens += len(prefix)

            def observed(changes):
                binding = parent | changes
                return tuple(binding[v] for v in columns) in joint_observations

            perturbations = chain(sorted(prefix, key=observed), perturbations)
        for index, changes in enumerate(perturbations):
            if len(records) >= policy.max_candidates:
                stops.add("total_candidates")
                break
            if index >= policy.max_candidates_per_parent:
                stops.add("candidates_per_parent")
                break
            modified = parent | changes
            candidate_id = instance_id(template, modified, snapshot)
            provenance = {
                "policy": POLICY_VERSION, "positive_parent_id": identity,
                "parent_parameters": {str(v): rdf_term(term) for v, term in sorted(parent.items())},
                "substitutions": [{"parameter": str(v), "from": rdf_term(parent[v]), "to": rdf_term(term)}
                                  for v, term in sorted(changes.items())],
            }
            row = {"instance_id": candidate_id, "perturbation": provenance}
            if any(term not in eligible[v] for v, term in changes.items()):
                row.update(status="incompatible", reason="outside_observed_role_universe")
            elif candidate_id in seen:
                row.update(status="duplicate")
            elif candidate_id in positive_ids:
                row.update(status="positive_after_substitution", reason="verified_positive_parent")
                seen.add(candidate_id)
            else:
                seen.add(candidate_id)
                instance = instantiate_reference(kg, template, modified, budget, matcher=matcher, measure=measure)
                instance["perturbation"] = provenance
                row.update(instance=instance, status="positive_after_substitution" if instance["answerability"] == "positive"
                           else instance["answerability"])
            records.append(row)
        if "total_candidates" in stops:
            break

    if not roles:
        stops.add("no_replaceable_parameters")
    if not verified_parents:
        stops.add("no_verified_positive_parent")
    if rejected_parents:
        stops.add("unverified_parents")
    if any(row["status"] == "indeterminate" for row in records):
        stops.add("indeterminate_candidates")
    counts = {key: sum(row["status"] == key for row in records)
              for key in ("verified_negative", "positive_after_substitution", "duplicate", "incompatible", "indeterminate")}
    count = counts["verified_negative"]
    return {
        **fields(kg.metadata),
        "schema_version": VERSION, "policy_version": POLICY_VERSION, "graph_fingerprint": snapshot,
        "template_id": template.template_id,
        "universe": {str(v): [rdf_term(term) for term in pool] for v, pool in pools.items()},
        "settings": {"replaceable": list(map(str, roles)), "max_substitutions": policy.max_substitutions,
                     "max_candidates_per_parent": policy.max_candidates_per_parent,
                     "max_candidates": policy.max_candidates, "seed": policy.seed},
        "parents": [ref for _, ref in verified_parents], "rejected_parents": rejected_parents,
        "candidates": records, "status_counts": counts,
        "negative_capacity": {"observed": count, "status": "exact" if not stops else "lower_bound" if count else "unknown"},
        "stop_reasons": sorted(stops),
        **({"strategy": "joint_guided", "screened_candidates": screens, "screening_limit": screening_limit}
           if joint_observations is not None else {}),
    }

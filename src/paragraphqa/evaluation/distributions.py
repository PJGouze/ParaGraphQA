"""Quota adherence and reference discrepancy with explicit stage inputs."""

from collections import Counter
from fractions import Fraction

from .models import missing, result


def histogram(values):
    return dict(sorted(Counter(values).items()))


def _shares(values):
    masses = {key: Fraction(str(value)) for key, value in values.items()}
    if any(value < 0 for value in masses.values()) or sum(masses.values()) != 1:
        raise ValueError("Distribution shares must be nonnegative and sum to one")
    return masses


def _tv(counts, shares):
    size = sum(counts.values())
    if not size:
        return result("not_applicable", denominator=0, reason="Empty observed distribution.")
    keys = counts.keys() | shares.keys()
    distance = sum(abs(Fraction(counts.get(key, 0), size) - shares.get(key, 0)) for key in keys) / 2
    return result("exact", float(distance), denominator=size)


def _validate_quotas(quotas):
    if any(type(value) is not int or value < 0 for value in quotas.values()):
        raise ValueError("Quotas must be nonnegative integer counts")


def compare(rows, admissible, spec):
    stages = {stage: missing("No common stratum specification.")
              for stage in ("target", "allocated", "produced", "admissible")}
    quota = missing("Compatible target shares, allocated quotas and instance strata are required.")
    reference = missing("An independent reference distribution and compatible strata are required.")
    if spec is None:
        return stages, quota, reference
    field = spec["field"]
    for stage, pool in (("produced", rows), ("admissible", admissible)):
        if pool is not None and all(isinstance(row.get(field), str) for row in pool):
            counts = histogram(row[field] for row in pool)
            size = len(pool)
            stages[stage] = result("exact", counts, denominator=size)
    target = _shares(spec["target"]) if "target" in spec else None
    allocated = spec.get("allocated")
    quotas = spec.get("requested_quotas", allocated)
    if target is not None:
        stages["target"] = result("exact", {key: str(value) for key, value in target.items()})
    if allocated is not None:
        _validate_quotas(allocated)
        stages["allocated"] = result("exact", allocated, denominator=sum(allocated.values()))
    if quotas is not None and target is not None:
        _validate_quotas(quotas)
        quota = result("exact" if stages["produced"]["status"] == "exact" else "unknown", {})
        for stage in ("produced", "admissible"):
            counts = stages[stage]["value"]
            if counts is None:
                quota["value"][stage] = missing("Stage strata or admissibility are missing.")
                continue
            total = sum(quotas.values())
            deficits = {key: max(0, amount - counts.get(key, 0)) for key, amount in quotas.items()}
            bounds = spec.get("capacity_by_stratum", {})
            confirmed, unresolved = {}, {}
            for key, deficit in deficits.items():
                capacity = bounds.get(key, {})
                if capacity.get("status") == "exact":
                    maximum = capacity["value"]
                    if type(maximum) is not int or maximum < counts.get(key, 0):
                        raise ValueError("Exact capacity must be an integer at least as large as the observed count")
                    confirmed[key] = max(0, quotas[key] - maximum)
                elif capacity.get("status") == "lower_bound" and capacity["value"] >= quotas[key]:
                    confirmed[key] = 0
                else:
                    confirmed[key] = None
                    if deficit:
                        unresolved[key] = deficit
                if capacity.get("status") == "exact" and deficit > confirmed[key]:
                    unresolved[key] = deficit - confirmed[key]
            quota["value"][stage] = {
                "tv": _tv(counts, target),
                "fulfilment": result("exact", (total - sum(deficits.values())) / total, denominator=total)
                if total else result("not_applicable", denominator=0),
                "deficits": deficits,
                "confirmed_infeasible": confirmed,
                "unresolved_deficits": unresolved,
            }
    if "reference" in spec and stages["produced"]["value"] is not None:
        ref = spec["reference"]
        if not ref.get("id") or ref.get("kind") not in {"uniform", "catalogue", "eligible_instances", "user_workload"}:
            raise ValueError("Reference distribution requires a population identifier and kind")
        reference = _tv(stages["produced"]["value"], _shares(ref["shares"]))
    return stages, quota, reference

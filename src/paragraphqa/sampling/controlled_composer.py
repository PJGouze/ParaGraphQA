"""Simultaneous quota allocation over a frozen pool of verified references."""
from collections import Counter, defaultdict
from fractions import Fraction
from random import Random
from time import perf_counter

from . import allocate_quotas
from .capacity_composer import fingerprint
from .capacity_profiles import DIMENSIONS, verified
from ..snapshot_identity import require_same
from ..configuration import positive_integer
from ..templates.reference import _rss_bytes


def _integer(value, name):
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a nonnegative integer")
    return value


def _objective(raw):
    fields = {"target", "ga_upper_bounds", "solver_states", "formulations_per_instance", "seed", "distributions"}
    if set(raw) - fields:
        raise ValueError("Unrecognized composition configuration fields")
    target = _integer(raw["target"], "target")
    limits = list(raw.get("ga_upper_bounds", []))
    if any(type(n) is not int or n < 1 for n in limits) or limits != sorted(set(limits)):
        raise ValueError("Ga upper bounds must be distinct increasing positive integers")
    maximum = raw.get("solver_states", 100_000)
    positive_integer(maximum, "solver_states")
    paraphrases = raw.get("formulations_per_instance", 1)
    _integer(paraphrases, "formulations_per_instance")
    seed = raw.get("seed", 0)
    if type(seed) is not int:
        raise ValueError("seed must be an integer")
    groups, names = [], set()
    for spec in raw.get("distributions", []):
        name = spec["name"]
        if not isinstance(name, str) or not name or name in names:
            raise ValueError("Distribution names must be distinct nonempty strings")
        names.add(name)
        buckets, keys = [], set()
        for bucket in spec["buckets"]:
            identifier, where = bucket["id"], bucket["where"]
            if not isinstance(identifier, str) or not identifier or identifier in keys:
                raise ValueError("Bucket IDs must be distinct within a distribution")
            keys.add(identifier)
            if not isinstance(where, dict) or not where or not set(where) <= set(DIMENSIONS):
                raise ValueError("A bucket needs at least one recognized dimension")
            if any(type(v) is not (int if k == "answer_arity" else str) for k, v in where.items()):
                raise ValueError("Bucket values must match the dimension type")
            if ("count" in bucket) == ("weight" in bucket):
                raise ValueError("Each bucket must specify either a count or a weight")
            buckets.append({"id": identifier, "where": where,
                            **({"count": _integer(bucket["count"], "quota")} if "count" in bucket
                               else {"weight": str(Fraction(str(bucket["weight"])))})})
        if not buckets or len({"count" in b for b in buckets}) != 1:
            raise ValueError("Each distribution needs buckets of the same quota kind")
        if "weight" in buckets[0]:
            if any(_overlap(a["where"], b["where"]) for i, a in enumerate(buckets) for b in buckets[i+1:]):
                raise ValueError("Share-based buckets must be disjoint; use explicit counts for overlapping quotas")
            weights = {b["id"]: Fraction(b["weight"]) for b in buckets}
            quotas = allocate_quotas(weights, target)
            total = sum(weights.values())
            buckets = [{**b, "count": quotas[b["id"]],
                        "target_share": str(weights[b["id"]] / total) if total else None} for b in buckets]
        groups.append({"name": name, "buckets": buckets})
    return {"target": target, "ga_upper_bounds": limits, "solver_states": maximum,
            "formulations_per_instance": paraphrases, "seed": seed, "distributions": groups}


def _overlap(left, right):
    return all(left[dimension] == right[dimension] for dimension in left.keys() & right.keys())


def _ga_bin(n, limits):
    if n == 0:
        return "0"
    lo = 1
    for hi in limits:
        if n <= hi:
            return f"{lo}-{hi}"
        lo = hi + 1
    return f"{lo}+"


def _pool(reports, limits):
    instances, rejected = {}, Counter()
    complete = bool(reports)
    scopes = []
    for report in reports:
        if report["schema_version"] != "0.4.0":
            raise ValueError("Expected 0.4.0 capacity population")
        scope = report["scope"]
        profiles = report["profiles"]
        if set(scope["template_ids"]) != {p["template_id"] for p in profiles}:
            raise ValueError("Population scope and profile templates disagree")
        if scopes:
            require_same(scope, scopes[0])
        scopes.append(scope)
        complete &= scope["complete"]
        for profile in profiles:
            require_same(scope, profile)
            complete &= profile.get("population_complete") is True
            rejected.update(profile["exclusions"])
            for candidate in profile["records"]:
                row, features = candidate["instance"], candidate["features"]
                require_same(scope, row)
                if not verified(row):
                    rejected["unverified_reference"] += 1
                    complete = False
                    continue
                if row["graph_fingerprint"] != scope["graph_fingerprint"] or row["template_id"] != profile["template_id"]:
                    raise ValueError("Reference does not belong to its population scope")
                values = {**features, "template_id": row["template_id"], "answer_arity": len(row["answer_variables"]),
                          "answerability": row["answerability"],
                          "ga_bin": _ga_bin(row["answer_graph"]["triple_count"], limits)}
                identity = row["instance_id"]
                if identity in instances:
                    if instances[identity]["features"] != values:
                        raise ValueError("Duplicate reference has conflicting composition features")
                    rejected["duplicate_reference"] += 1
                    continue
                instances[identity] = {"instance": row, "features": values}
    return instances, rejected, complete, scopes


def _matches(features, where):
    return all(features.get(field) == value for field, value in where.items())


def _solve(signatures, quotas, budget):
    """Bounded exact search over counts of interchangeable membership signatures."""
    groups = sorted(signatures.items(), key=lambda item: (-sum(item[0]), item[0]))
    suffix = [[0] * len(quotas) for _ in range(len(groups) + 1)]
    for i in reversed(range(len(groups))):
        flags, ids = groups[i]
        suffix[i] = [tail + len(ids) * flag for tail, flag in zip(suffix[i+1], flags)]
    def children(index, remaining, choices, flags, ids, lower, upper):
        for n in range(upper, lower - 1, -1):
            yield index + 1, tuple(q - n * flag for q, flag in zip(remaining, flags)), (ids, n, choices)

    pending = [iter([(0, quotas, None)])]
    seen = set()
    states = 0
    while pending:
        state = next(pending[-1], None)
        if state is None:
            pending.pop()
            continue
        i, remaining, choices = state
        token = i, remaining
        if token in seen:
            continue
        if states >= budget:
            return None, states, False
        seen.add(token)
        states += 1
        if not any(remaining):
            result = []
            while choices is not None:
                ids, used, choices = choices
                result.extend(ids[:used])
            return sorted(result), states, True
        if i == len(groups) or any(q < 0 or q > cap for q, cap in zip(remaining, suffix[i])):
            continue
        flags, ids = groups[i]
        upper = min(len(ids), *(q for q, flag in zip(remaining, flags) if flag))
        lower = max(0, *(q - cap for q, cap, flag in zip(remaining, suffix[i+1], flags) if flag))
        pending.append(children(i, remaining, choices, flags, ids, lower, upper))
    return None, states, True


def _logical_conflict(groups, target):
    buckets = [b for g in groups for b in g["buckets"]]
    if any(b["count"] > target for b in buckets):
        return True
    if any(left["count"] > right["count"] and right["where"].items() <= left["where"].items()
           for left in buckets for right in buckets):
        return True
    if any(left["count"] + right["count"] > target and not _overlap(left["where"], right["where"])
           for i, left in enumerate(buckets) for right in buckets[i+1:]):
        return True
    return any(sum(b["count"] for b in g["buckets"]) > target and
               all(not _overlap(a["where"], b["where"])
                   for i, a in enumerate(g["buckets"]) for b in g["buckets"][i+1:]) for g in groups)


def _distributions(groups, pool, selected, target):
    result = []
    for group in groups:
        rows = []
        for bucket in group["buckets"]:
            present = sum(_matches(entry["features"], bucket["where"]) for entry in pool.values())
            achieved = sum(_matches(pool[k]["features"], bucket["where"]) for k in selected)
            rows.append({**bucket, "available": present, "selected": achieved,
                         "available_share": present / len(pool) if pool else None,
                         "selected_share": achieved / len(selected) if selected else None,
                         "pool_deficit": max(0, bucket["count"] - present),
                         "deficit": max(0, bucket["count"] - achieved)})
        requested = sum(b["count"] for b in rows)
        disjoint = all(not _overlap(a["where"], b["where"]) for i, a in enumerate(rows) for b in rows[i+1:])
        tv = None
        if disjoint and requested == target and target and selected:
            shares = [Fraction(b["target_share"]) if b.get("target_share") is not None
                      else Fraction(b["count"], target) for b in rows]
            achieved = [Fraction(b["selected"], len(selected)) for b in rows]
            tv = float((sum(abs(a-b) for a,b in zip(shares, achieved)) + 1 - sum(achieved)) / 2)
        result.append({"name": group["name"], "buckets": rows, "disjoint": disjoint, "tv": tv,
                       "quota_fulfilment": (sum(min(b["selected"], b["count"]) for b in rows) / requested
                                            if disjoint and requested else None)})
    return result


def compose_verified(reports, config, *, approval=None, measure=False):
    """Evaluate simultaneous constraints and apply an alternative only with matching approval."""
    started = perf_counter()
    request = _objective(config)
    target, groups = request["target"], request["distributions"]
    pool, exclusions, complete, scopes = _pool(reports, request["ga_upper_bounds"])
    order = sorted(pool)
    Random(request["seed"]).shuffle(order)
    buckets = [b for g in groups for b in g["buckets"]]
    signatures = defaultdict(list)
    for key in order:
        signatures[(1, *(_matches(pool[key]["features"], b["where"]) for b in buckets))].append(key)
    logical = _logical_conflict(groups, target)
    selected, states, exhausted = (None, 0, True) if logical else _solve(
        signatures, (target, *(b["count"] for b in buckets)), request["solver_states"])
    within = "feasible" if selected is not None else "infeasible" if exhausted else "indeterminate"
    individually = bool(buckets and len(pool) >= target and all(
        b["count"] <= min(target, sum(_matches(row["features"], b["where"]) for row in pool.values()))
        and target - b["count"] <= sum(not _matches(row["features"], b["where"]) for row in pool.values())
        for b in buckets))
    feasibility = ("feasible" if selected is not None else
                   "incompatible_constraints" if logical or (complete and exhausted and individually) else
                   "infeasible_in_verified_population" if complete and exhausted else "indeterminate")
    proposal = decision = None
    alternatives = []
    if selected is None:
        context = {"request": request, "pool": [(key, pool[key]["features"]) for key in sorted(pool)],
                   "scopes": scopes}
        eligible = [key for key in order if any(
            bucket["count"] and _matches(pool[key]["features"], bucket["where"]) for bucket in buckets)]
        known_subsets = set()
        for method, candidates in (("seeded_pool_prefix", order), ("requested_categories_only", eligible)):
            if method == "requested_categories_only" and not buckets:
                continue
            proposed = sorted(candidates[:target])
            if tuple(proposed) in known_subsets:
                continue
            known_subsets.add(tuple(proposed))
            effective_groups = [{"name": group["name"], "buckets": [
                {"id": b["id"], "where": b["where"],
                 "count": sum(_matches(pool[key]["features"], b["where"]) for key in proposed)}
                for b in group["buckets"]]} for group in groups]
            payload = {"method": method, "target": len(proposed), "selected_ids": proposed,
                       "distributions": effective_groups}
            alternatives.append({"proposal_id": fingerprint([context, payload]), **payload})
        proposal = alternatives[0]
        if approval is not None:
            reason = approval.get("reason")
            accepted = next((p for p in alternatives if p["proposal_id"] == approval.get("proposal_id")), None)
            if accepted is None or not isinstance(reason, str) or not reason.strip():
                raise ValueError("Approval must cite a current proposal and record a reason")
            proposal = accepted
            selected = proposal["selected_ids"]
            decision = {"proposal_id": proposal["proposal_id"], "reason": reason}
    elif approval is not None:
        raise ValueError("The exact objective is feasible; no adjustment needs approval")
    selected = selected if selected is not None else []
    return {
        "schema_version": "0.4.0", "request": request, "feasibility": feasibility,
        "within_verified_pool": within, "solver_states": states, "solver_decided": exhausted,
        "scopes": scopes, "population_complete": complete, "available_instances": len(pool),
        "selected_ids": selected, "selected": [pool[key] for key in selected],
        "distributions": _distributions(groups, pool, selected, target),
        "allocation_status": "approved_adjustment" if decision else "exact" if within == "feasible" else "awaiting_approval",
        "proposal": proposal, "alternatives": alternatives, "approval": decision,
        "effective_distributions": (_distributions(proposal["distributions"], pool, selected, proposal["target"])
                                    if decision else None),
        "coverage": {"selected": len(selected), "verified_population": len(pool),
                     "fraction": len(selected) / len(pool) if pool else None},
        "exclusions": dict(exclusions),
        "stages": {"formal": len(selected), "requested_linguistic_variants": len(selected) * request["formulations_per_instance"],
                   "realized_variants": None, "accepted_variants": None},
        **({"costs": {"seconds": perf_counter() - started, "process_peak_rss_bytes": _rss_bytes()}} if measure else {}),
    }

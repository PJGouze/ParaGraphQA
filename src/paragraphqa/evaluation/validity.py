"""Profiles of answers and archived formal validation."""

from collections import Counter

from ..patterns.model import decode_term
from ..templates.instance_model import answer_columns, answer_terms, term_key
from .distributions import histogram
from .models import missing, result


def tuple_answer_profile(rows):
    """Report versioned tuple counts separately from the historical scalar metric."""
    records = {}
    for row in rows:
        if "answer_variables" not in row:
            continue
        status = row.get("completeness_status", {}).get("answers")
        if row.get("validation_status") == "error":
            status = "error"
        cardinality = len(set(map(answer_terms, row["answers"]))) if status in ("exact", "lower_bound") else None
        records[row["instance_id"]] = {"arity": len(answer_columns(row)), "status": status, "tuples": cardinality}
    return records


def answer_profile(rows):
    types = []
    exact = []
    bounds = {}
    exceptional = {}
    for row in rows:
        if "answer_variables" in row:
            exceptional[row["instance_id"]] = "unsupported"
            types.append("unknown")
            continue
        answer_terms = row.get("answers")
        status = row.get("completeness_status", {}).get("answers")
        if row.get("validation_status") == "error" or status in ("error", "incompatible", "unsupported"):
            exceptional[row["instance_id"]] = "error" if row.get("validation_status") == "error" else status
            types.append("unknown")
            continue
        if answer_terms is None or status not in ("exact", "lower_bound"):
            types.append("unknown")
            continue
        cardinality = len({term_key(decode_term(term)) for term in answer_terms})
        if status == "lower_bound":
            bounds[row["instance_id"]] = cardinality
            types.append("unknown")
            continue
        exact.append(cardinality)
        kinds = {term["kind"] for term in answer_terms}
        types.append("empty" if not kinds else next(iter(kinds)) if len(kinds) == 1 else "mixed")
    n = len(rows)
    if not n:
        return result("not_applicable", denominator=0), types
    counts = histogram(exact)
    cardinality = (
        result("exact", {k: v / n for k, v in counts.items()}, denominator=n)
        if len(exact) == n else missing("Some answer sets are incomplete or missing.")
    )
    return result(cardinality["status"], {
        "cardinality_distribution": cardinality,
        "exact_cardinality_counts": counts,
        "empty_singleton_multi_exact_counts": {
            "empty": counts.get(0, 0), "singleton": counts.get(1, 0),
            "multi": sum(v for k, v in counts.items() if k > 1),
        },
        "cardinality_lower_bounds": bounds,
        "unknown_cardinality": n - len(exact) - len(bounds) - len(exceptional),
        "exceptional_cardinality_statuses": exceptional,
        "answer_type_counts": histogram(types),
        "answer_type_proportions": {k: v / n for k, v in sorted(Counter(types).items())},
    }, denominator=n), types

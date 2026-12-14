"""Coverage against an independently declared key universe."""

from .models import missing, result


def coverage(rows, oracle):
    if oracle is None:
        return missing("An independent versioned universe and key field are required.")
    if not oracle.get("version") or oracle.get("type") not in {
        "exhaustive_oracle", "catalogue", "eligible_population", "targeted_reference_contracts",
    }:
        raise ValueError("Coverage oracle requires a version and a population type")
    universe = set(oracle["keys"])
    if not universe:
        return result("not_applicable", denominator=0, reason="Empty universe.")
    field = oracle["field"]
    keys = {row[field] for row in rows if row.get(field) is not None}
    unresolved = sum(row.get(field) is None for row in rows)
    covered = universe & keys
    return result("lower_bound" if unresolved else "exact", {
        "coverage": len(covered) / len(universe),
        "covered": sorted(covered),
        "uncovered_observed": sorted(universe - covered),
        "unresolved_items": unresolved,
        "universe_version": oracle["version"],
        "key_field": field, "universe_type": oracle["type"],
    }, denominator=len(universe))

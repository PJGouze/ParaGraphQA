"""Survival rates for observed dispositions on a fixed unit."""

from .models import missing, result


def stage_profile(stages):
    if stages is None:
        return missing("No stage dispositions on matched counting units supplied.")
    profiles = []
    for stage in stages:
        if stage.get("kind") == "expansion":
            profiles.append({**stage, "survival": result("not_applicable", reason="Unit expansion.")})
            continue
        if not stage.get("unit") or not stage.get("stage"):
            raise ValueError("A filtering stage requires its name and counting unit")
        counts = stage["dispositions"]
        required = {"pass", "rejected", "unresolved"}
        if not required <= counts.keys() or any(type(n) is not int or n < 0 for n in counts.values()):
            raise ValueError("Dispositions must include pass, rejected and unresolved counts")
        n = sum(counts.values())
        if n != stage["entered"]:
            raise ValueError("Dispositions must partition stage entrants")
        profiles.append({
            **stage,
            "survival": result("exact", counts["pass"] / n, denominator=n)
            if n else result("not_applicable", denominator=0),
            "disposition_rates": {key: value / n for key, value in counts.items()} if n else {},
        })
    return result("exact", profiles)


def archive_retention(observations):
    """Translate 12-C retention counters into one stage per template traversal."""
    return [{
        "stage": "archive_retention", "unit": "observed_raw_parameter_tuple",
        "stratum": row.get("stratum"), "template_id": row["template_id"],
        "entered": row["tuples_observed"],
        "dispositions": {
            "pass": row["instances_emitted"],
            "rejected": 0, "unresolved": 0,
            "instance_limit": row["excluded_by_instance_limit"],
            "byte_limit": row["excluded_by_byte_limit"],
        },
        "scope": row["selection_population"],
    } for row in observations]

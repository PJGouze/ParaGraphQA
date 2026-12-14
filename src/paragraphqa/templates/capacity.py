"""Counts whose guarantees follow from the search and portable profile."""
from random import Random


def count_status(observed, exact=False):
    return {"status": "exact" if exact else "lower_bound" if observed else "unknown",
            "value": observed if exact else None, "observed_lower_bound": observed}


def select_tuples(ordered, limit, strategy="deterministic", seed=0):
    """Sample distinct tuples from the observed set, irrespective of multiplicity."""
    if strategy == "deterministic":
        return ordered[:limit]
    if strategy == "sample_distinct":
        return Random(seed).sample(ordered, min(limit, len(ordered)))
    raise ValueError("Unknown tuple selection strategy")

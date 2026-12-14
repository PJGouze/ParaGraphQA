"""Count-based intrinsic profiles."""

from math import exp, log

from .distributions import histogram
from .models import missing, result


def diversity(labels):
    if not labels:
        return result("not_applicable", denominator=0)
    if any(label is None for label in labels):
        return missing("Missing category annotations.")
    counts = histogram(labels)
    n = len(labels)
    entropy = -sum((count / n) * log(count / n) for count in counts.values())
    return result("exact", {"D0": len(counts), "D1": exp(entropy), "counts": counts,
                            "proportions": {key: count / n for key, count in counts.items()}}, denominator=n)

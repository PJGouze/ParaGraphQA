"""Shared result semantics."""

STATUSES = ("exact", "lower_bound", "unknown", "not_applicable", "unsupported", "incompatible", "error")


def result(status, value=None, *, denominator=None, reason=None):
    return dict(status=status, value=value, denominator=denominator, reason=reason)


def missing(reason):
    return result("unknown", reason=reason)

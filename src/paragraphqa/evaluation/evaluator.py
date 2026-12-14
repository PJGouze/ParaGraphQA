"""Evaluate one frozen snapshot with optional independently supplied annotations."""

from collections import defaultdict
import json
from pathlib import Path

from .complexity import inspect
from .coverage import coverage
from .distributions import compare, histogram
from .diversity import diversity
from .evidence import witnesses
from .models import missing, result
from .registry import DEFERRED
from .process import stage_profile
from .validity import answer_profile, tuple_answer_profile


def load_instances(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def _unique(rows, fingerprint):
    groups = defaultdict(list)
    for row in rows:
        if row["graph_fingerprint"] != fingerprint:
            raise ValueError("Instance belongs to a different graph snapshot")
        groups[row["instance_id"]].append(row)
    selected = []
    for _, copies in sorted(groups.items()):
        # Preserve one coherent witness/parameter record. Prefer exact annotations
        # and larger exports, then use a stable tie-break across portfolios.
        def priority(row):
            status = row.get("completeness_status", {})
            return (
                tuple(("unknown", "lower_bound", "exact").index(status[field])
                      if status.get(field) in ("unknown", "lower_bound", "exact") else -1
                      for field in ("answers", "evidence_search", "evidence_export")),
                row.get("evidence_bindings_exported", 0),
                json.dumps(row, sort_keys=True),
            )
        selected.append(max(copies, key=priority))
    return selected


def _completeness(records):
    observed = defaultdict(lambda: defaultdict(set))
    for row in records:
        for field in ("answers", "evidence_search", "evidence_export", "sparql_replay"):
            observed[row["instance_id"]][field].add(row.get("completeness_status", {}).get(field, "missing"))
    return dict(sorted(observed.items()))


def _richness(values):
    if any(value is None for value in values):
        return missing("Missing or unclassified labels.")
    return result("exact", len({label for labels in values for label in labels}), denominator=len(values))


def _structure(rows, parsed):
    n = len(rows)
    analyzed = [query for query in parsed if query is not None]
    if not n:
        return result("not_applicable", denominator=0)
    operators = histogram(op for query in analyzed for op in query["operators"])
    unknown = sum(not row.get("answer_query") and row.get("compilation_status") != "unsupported"
                  for row in rows)
    return result("unknown" if unknown else "exact" if analyzed else "incompatible", {
        "relation_edge_histogram": histogram(q["relation_edges"] for q in analyzed),
        "triple_pattern_histogram": histogram(q["triple_patterns"] for q in analyzed),
        "type_constraint_histogram": histogram(q["type_constraints"] for q in analyzed),
        "operator_counts": operators,
        "operator_frequencies": {op: count / len(analyzed) for op, count in operators.items()},
        "missing_query": unknown, "out_of_fragment": n - unknown - len(analyzed),
    }, denominator=len(analyzed))


def _capacity(fingerprint, observations):
    if observations is None:
        return missing("No capacity traversal observations supplied.")
    if any(row["graph_fingerprint"] != fingerprint for row in observations):
        raise ValueError("Capacity observation belongs to a different graph snapshot")
    entries = set()
    for row in observations:
        entry = {"template_id": row["template_id"], "configuration": row.get("configuration"),
                 "traversal": row.get("discovery"), "selection_population": row.get("selection_population")}
        for key in ("formal", "portable", "symmetry_reduced_formal"):
            source = row.get(key)
            if source is None or source["status"] not in ("exact", "lower_bound"):
                entry[key] = missing("Capacity unresolved.")
            else:
                status = source["status"]
                entry[key] = result(status, source["value"] if status == "exact" else source["observed_lower_bound"])
        entries.add(json.dumps(entry, sort_keys=True))
    return result("exact", [json.loads(entry) for entry in sorted(entries)], denominator=len(entries))


def evaluate(kg, instances, *, annotations=None, capacities=None):
    """Return a versioned report for a loaded KG and iterable of annotated records."""
    config = annotations or {}
    fingerprint = kg.metadata["graph_sha256"]
    records = list(instances)
    rows = _unique(records, fingerprint)
    eligibility = config.get("eligibility_field")
    admissible = None
    if eligibility and all(type(row.get(eligibility)) is bool for row in rows):
        admissible = [row for row in rows if row[eligibility]]
    parsed = [inspect(row) for row in rows]
    metrics = {key: result("unsupported", reason=reason) for key, reason in DEFERRED.items()}
    metrics["M01"] = _structure(rows, parsed)
    metrics["M02"] = result("exact", {
        **{key: _richness([[row[key]] if row.get(key) is not None else None for row in rows])
           for key in ("topology_id", "structural_pattern_id", "template_id")},
        **{key: _richness([query[key] if query and query["schema_complete"] else None for query in parsed])
           for key in ("relations", "classes")},
        "domains": _richness([row.get("domains") for row in rows]),
    })
    rooted = [row.get("gp_rooted_class") for row in rows]
    metrics["M03"] = missing("GrailQA++ compatible rooted classes are required.")
    if not rows:
        metrics["M03"] = result("not_applicable", denominator=0)
    elif all(rooted):
        counts = histogram(rooted)
        metrics["M03"] = result("exact", {
            "counts": counts, "proportions": {key: value / len(rows) for key, value in counts.items()},
        }, denominator=len(rows))
    metrics["M04"], answer_types = answer_profile(rows)
    tuples = tuple_answer_profile(rows)
    metrics["M08"] = result("exact", {
        "template": diversity([row.get("template_id") for row in rows]),
        "topology": diversity([row.get("topology_id") for row in rows]),
        "answer_type": diversity(answer_types),
    })
    metrics["M14"] = coverage(rows, config.get("oracle"))
    stages, metrics["M15"], metrics["M16"] = compare(rows, admissible, config.get("distribution"))
    metrics["M17"] = _capacity(fingerprint, capacities)
    metrics["M18"] = witnesses(kg.graph, rows)
    metrics["M20"] = stage_profile(config.get("stages"))
    return {
        "schema_version": "0.1.0", "graph_fingerprint": fingerprint,
        "dataset": {
            "archived_or_supplied_records": len(records), "distinct_instances": len(rows),
            "duplicate_records": len(records) - len(rows),
            "admissible_instances": len(admissible) if admissible is not None else None,
            "completeness_disagreements": {
                identity: {field: sorted(values) for field, values in fields.items() if len(values) > 1}
                for identity, fields in _completeness(records).items()
                if any(len(values) > 1 for values in fields.values())
            },
            "recorded_validation_statuses": histogram(row.get("validation_status", "unknown") for row in rows),
        },
        "parameters": config, "distributions": stages, "metrics": dict(sorted(metrics.items())),
        "adaptations": {
            "EKA-M03": diversity([query["local_rooted_shape"] if query else None for query in parsed]),
            **({"answer_tuple_profile_v1": tuples} if tuples else {}),
        },
    }

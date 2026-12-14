"""Independent human annotations and auditable correction/adjudication."""
from collections import Counter
from copy import deepcopy
from math import isfinite

from .pipeline import _variant_id, prepare, validate

DECISIONS = ("accept", "reject", "undetermined", "correct")


def review(report, event, template, reference, lexicon):
    report = deepcopy(report)
    reviewer = event["reviewer"].strip()
    decision = event["decision"]
    role = event.get("role", "annotator")
    if report["mode"] == "automatic":
        raise ValueError("Human review requires semi-automatic or systematic mode")
    if not reviewer or decision not in DECISIONS or role not in ("annotator", "adjudicator"):
        raise ValueError("Invalid reviewer, role or decision")
    if (report["lineage"]["instance_id"] != reference["instance_id"]
            or report["lineage"]["template_id"] != template.template_id):
        raise ValueError("Review input differs from archived lineage")
    from ..sampling.capacity_composer import fingerprint
    if report["lineage"]["reference_sha256"] != fingerprint(reference):
        raise ValueError("Review reference hash differs from archived lineage")
    item = next((r for r in report["candidates"] if r["id"] == event["variant_id"]), None)
    if item is None:
        raise ValueError("Unknown variant")
    if item["status"] != "pending":
        raise ValueError("Only pending variants can be reviewed")
    previous = [e for e in report["review_events"] if e["variant_id"] == item["id"]]
    if any(e["reviewer"] == reviewer for e in previous):
        raise ValueError("Require independent reviewer identities")
    prior = [e for e in previous if e["role"] == "annotator"]
    if (role == "adjudicator" and len(prior) != 2 or role == "annotator" and len(prior) >= 2):
        raise ValueError("Adjudication requires two independent first-pass annotations")
    for field in ("naturalness", "semantic_fidelity"):
        if event.get(field) is not None and (type(event[field]) is not int or not 1 <= event[field] <= 5):
            raise ValueError("Ratings must be integers from 1 to 5")
    if role == "annotator" and any(event.get(f) is None for f in ("naturalness", "semantic_fidelity")):
        raise ValueError("Record naturalness and semantic fidelity before deciding")
    fields = ("review_seconds", "correction_seconds", "adjudication_seconds")
    times = {key: event.get(key, 0) for key in fields}
    if any(type(n) not in (int, float) or not isfinite(n) or n < 0 for n in times.values()):
        raise ValueError("Record nonnegative finite active person-time")
    if (role != "adjudicator" and times["adjudication_seconds"] or
            role == "adjudicator" and times["review_seconds"] or
            decision != "correct" and times["correction_seconds"]):
        raise ValueError("Time fields must match the role and action")
    if decision == "accept" and (item["validation"]["reference_checks"] or
            item["validation"]["semantic_parse"]["status"] == "semantic_difference"):
        raise ValueError("Correct or reject a confirmed contract mismatch or reference safety finding")
    record = {"variant_id": item["id"], "reviewer": reviewer, "decision": decision, "role": role,
              "naturalness": event.get("naturalness"), "semantic_fidelity": event.get("semantic_fidelity"), **times}
    if decision == "correct":
        if role != "adjudicator":
            raise ValueError("Corrections follow two independent annotations and are submitted by an adjudicator")
        text = event.get("corrected_text", "").strip()
        identifier = _variant_id(reference, text)
        if not text or any(c["id"] == identifier for c in report["candidates"]):
            raise ValueError("Correction must be a new nonempty formulation")
        frame, lexical, expected, context = prepare(template, reference, lexicon)
        validation = validate(text, frame, lexical, expected, context, reference, lexicon)
        item["status"] = "reject"
        item["corrected_to"] = identifier
        record["corrected_variant_id"] = identifier
        report["candidates"].append({"id": identifier, "text": text, "status": "pending",
                                     "automatic": validation["decision"], "validation": validation,
                                     "attempt_refs": [], "corrected_from": item["id"]})
    elif role == "adjudicator" or len(prior) == 1 and prior[0]["decision"] == decision:
        item["status"] = decision
    report["review_events"].append(record)
    return report


def human_metrics(rows):
    annotations, accepted = {}, set()
    review_seconds = correction_seconds = adjudication_seconds = 0
    events, corrected = 0, 0
    generated = set()
    for report in rows:
        generated.update(c["id"] for c in report["candidates"])
        accepted.update(c["id"] for c in report["candidates"] if c["status"] == "accept")
        for e in report["review_events"]:
            events += 1
            corrected += e["decision"] == "correct"
            review_seconds += e["review_seconds"]
            correction_seconds += e["correction_seconds"]
            adjudication_seconds += e["adjudication_seconds"]
            if e["role"] == "annotator":
                annotations.setdefault(e["variant_id"], []).append(e)
    pairs = [items for items in annotations.values() if len(items) == 2]
    choices = Counter(item["decision"] for pair in pairs for item in pair)
    observed = sum(a["decision"] == b["decision"] for a, b in pairs) / len(pairs) if pairs else None
    expected = sum((n / (2 * len(pairs))) ** 2 for n in choices.values()) if pairs else None
    human_accepted = len(accepted & set(annotations))
    ratings = {}
    for key in ("naturalness", "semantic_fidelity"):
        values = [e[key] for group in annotations.values() for e in group if e[key] is not None]
        ratings[key] = sum(values) / len(values) if values else None
    return {"status": "recorded" if events else "pending", "events": events, "independent_pairs": len(pairs),
            "human_accepted": human_accepted, "review_rate": len(annotations) / len(generated) if generated else None,
            "mean_annotator_ratings": ratings,
            "decision_agreement": observed,
            "decision_kappa": (observed - expected) / (1 - expected) if expected is not None and expected < 1 else None,
            "review_seconds": review_seconds, "correction_seconds": correction_seconds,
            "adjudication_seconds": adjudication_seconds,
            "correction_rate": corrected / len(annotations) if annotations else None,
            "seconds_per_human_accepted_variant": (review_seconds + correction_seconds) / human_accepted
            if human_accepted else None}

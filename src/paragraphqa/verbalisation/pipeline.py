"""Generate, validate and archive questions without leaking reference material."""
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
import re
from time import perf_counter

from ..patterns.model import decode_term
from ..sampling.capacity_composer import fingerprint
from ..sampling.capacity_profiles import verified
from ..templates.reference import _rss_bytes
from . import Grounding, verbalise
from .controlled_language import QUOTED, parse_independent, textual_entailment
from .semantic import (ParseIssue, compare_contracts, construct_frame, contract_of, label_cache, read_frame)

MODES = ("automatic", "semi_automatic", "systematic")
SAFE_DIAGNOSTICS = frozenset({"answer_projection", "missing_constraint", "additional_constraint", "type_constraint",
                              "relation_direction", "shared_identity", "unsupported_surface", "unresolved_term",
                              "ambiguous_entity", "semantic_difference", "unsupported_guard", "inconsistent_parameter"})
PRESUPPOSITION = re.compile(r"\b(?:there (?:is|are) no|has no (?:answer|match)|unanswerable|"
                            r"at least one (?:exists|matches)|the only (?:answer|matching)|"
                            r"(?:is|are) guaranteed to (?:exist|match))\b", re.I)


@dataclass(frozen=True)
class PipelineConfig:
    mode: str = "automatic"
    formulations: int = 2
    max_attempts: int = 2
    seed: int = 0

    def __post_init__(self):
        if self.mode not in MODES or type(self.seed) is not int:
            raise ValueError("Invalid review mode or seed")
        if type(self.formulations) is not int or self.formulations < 0:
            raise ValueError("Formulations must be a nonnegative integer")
        if type(self.max_attempts) is not int or self.max_attempts < 1:
            raise ValueError("Attempts must be a positive integer")


def prepare(template, reference, lexicon, context=None):
    if not verified(reference) or reference["template_id"] != template.template_id:
        raise ValueError("Expected a complete verified reference for this template")
    from rdflib import Variable

    parameters = {Variable(v): decode_term(t) for v, t in reference["parameters"].items()}
    if list(map(str, template.answer_variables)) != reference["answer_variables"]:
        raise ValueError("Reference columns differ from the template")
    expected = contract_of(template, parameters)
    frame, lexical = construct_frame(template, parameters, lexicon)
    if compare_contracts(expected, read_frame(frame)) != "canonical_identity":
        raise ValueError("Independent frame reconstruction differs from the native contract")
    return frame, lexical, expected, context or label_cache(lexicon)


def _contains(question, phrase, lexical_spans=None):
    if not phrase:
        return False
    pattern = r"(?<!\w)" + re.escape(phrase) + r"(?!\w)"
    if lexical_spans is None:
        return re.search(pattern, question, re.I) is not None
    return any(match.start() < end and start < match.end()
               for match in re.finditer(pattern, question, re.I) for start, end in lexical_spans)


def _reference_checks(question, lexical, reference, lexicon, *, lexical_spans=None):
    authorized = {decode_term(entry["term"]) for entry in lexical}
    allowed_labels = {entry["label"].strip('"').casefold() for entry in lexical}
    checks = []
    terms = {decode_term(term) for row in reference["answers"] for term in row} - authorized
    for term in terms:
        label = lexicon.resolve(term, "entity")
        aliases = {text for _, _, _, text in lexicon.labels.get(term, ())
                   if lexicon.collisions(text) == [str(term)]}
        if not label.ambiguous_with and label.source != "formal_fallback":
            aliases.add(label.text.strip('"'))
        if term.n3().startswith("<"):
            aliases.add(str(term))
        if any(text.casefold() not in allowed_labels and len(text) > 1 and _contains(question, text, lexical_spans)
               for text in aliases):
            checks.append("answer_disclosure")
            break
    if PRESUPPOSITION.search(question):
        checks.append("unjustified_presupposition")
    return checks


def validate(question, frame, lexical, contract, context, reference, lexicon):
    """Run independent reconstruction before consulting any gold answer."""
    entailment = textual_entailment(question, frame, lexical)
    try:
        reconstructed = parse_independent(question, context)
        parsed = {"status": compare_contracts(contract, reconstructed), "codes": []}
        if parsed["status"] == "semantic_difference":
            parsed["codes"].append("semantic_difference")
    except (ParseIssue, ValueError, KeyError) as error:
        code = str(error) if isinstance(error, ParseIssue) else "unsupported_surface"
        parsed = {"status": "undetermined", "codes": [code]}
    lexical_spans = None
    if entailment["status"] == "accept" and parsed["status"] == "canonical_identity":
        # The complete controlled grammar has been checked. Keep quoted values,
        # including predicate, class and guard labels, in disclosure matching.
        lexical_spans = tuple(match.span() for match in re.finditer(QUOTED, question)) or None
    reference_checks = _reference_checks(question, lexical, reference, lexicon, lexical_spans=lexical_spans)
    codes = sorted(set(entailment["codes"] + parsed["codes"]) & SAFE_DIAGNOSTICS)
    if reference_checks or parsed["status"] == "semantic_difference" or entailment["status"] == "reject":
        disposition = "reject"
    elif entailment["status"] == "accept" and parsed["status"] in ("canonical_identity", "demonstrated_equivalence"):
        disposition = "accept"
    else:
        disposition = "undetermined"
    return {"textual_entailment": entailment, "semantic_parse": parsed, "reference_checks": reference_checks,
            "decision": disposition, "feedback": codes}


def _variant_id(reference, question):
    return "q-" + fingerprint([reference["instance_id"], question.strip()])[:24]


def run_instance(template, reference, lexicon, backend, config=None, *, context=None, measure=False):
    config = config or PipelineConfig()
    started = perf_counter()
    frame, lexical, expected, context = prepare(template, reference, lexicon, context)
    attempts, candidates = [], {}
    unsafe_lexicalization = "answer_disclosure" in _reference_checks(
        " ".join(entry["label"] for entry in lexical), lexical, reference, lexicon)
    for slot in range(config.formulations):
        feedback = []
        for attempt in range(config.max_attempts):
            seed = (config.seed + slot * config.max_attempts + attempt) % 2**31
            payload = {"frame": deepcopy(frame), "lexical_context": deepcopy(lexical), "diagnostics": list(feedback)}
            before = perf_counter()
            emission = ({"status": "unsupported", "reason": "lexical_context_withheld", "text": None}
                        if unsafe_lexicalization else backend.generate(payload, seed=seed, variant=slot + attempt))
            text = emission.get("text")
            record = {"slot": slot, "attempt": attempt, "seed": seed, "generator": backend.name,
                      "input_digest": fingerprint(payload), "diagnostics_sent": list(feedback), "generation": emission}
            if text:
                decision = validate(text, frame, lexical, expected, context, reference, lexicon)
                identifier = _variant_id(reference, text)
                record.update(variant_id=identifier, validation=decision)
                automatic = decision["decision"]
                review = config.mode == "systematic" or config.mode == "semi_automatic" and automatic != "accept"
                candidates.setdefault(identifier, {"id": identifier, "text": text.strip(), "automatic": automatic,
                                                    "status": "pending" if review else automatic,
                                                    "validation": decision, "attempt_refs": []})["attempt_refs"].append(
                    [slot, attempt])
                feedback = decision["feedback"]
            if measure:
                record["seconds"] = perf_counter() - before
            attempts.append(record)
            if not text or record["validation"]["decision"] == "accept":
                break
    from ..sampling.capacity_profiles import template_features
    from ..snapshot_identity import fields

    lineage = {**fields(reference), **template_features(template), "instance_id": reference["instance_id"],
               "snapshot": reference["graph_fingerprint"], "reference_sha256": fingerprint(reference),
               "ga_size": reference["answer_graph"]["triple_count"], "answerability": reference["answerability"]}
    return {"schema_version": "0.5.0", "lineage": lineage, "mode": config.mode, "frame": frame,
            "lexical_context": [] if unsafe_lexicalization else lexical, "frame_verification": "canonical_identity", "attempts": attempts,
            "candidates": list(candidates.values()), "review_events": [],
            **({"costs": {"seconds": perf_counter() - started, "process_peak_rss_bytes": _rss_bytes()}} if measure else {})}


def canonical_baseline(template, reference, lexicon):
    return verbalise(Grounding.from_instance(reference), lexicon, template=template)


def summarize(rows):
    selected, verbalized, accepted = {}, {}, {}
    alternatives, accepted_variants = Counter(), Counter()
    for row in rows:
        meta = row["lineage"]
        identity = meta["instance_id"]
        selected[identity] = meta
        for item in row["candidates"]:
            alternatives[item["id"]] += 1
            verbalized[identity] = meta
            if item["status"] == "accept":
                accepted_variants[item["id"]] += 1
                accepted[identity] = meta
    dimensions = ("family_id", "directed_topology_id", "undirected_topology_id", "answer_arity",
                  "ga_size", "answerability")
    distributions = {}
    for field in dimensions:
        stages = {label: dict(Counter(str(meta[field]) for meta in group.values()))
                  for label, group in (("selected", selected), ("verbalized", verbalized), ("accepted", accepted))}
        stages["deficit"] = {key: n - stages["accepted"].get(key, 0) for key, n in stages["selected"].items()}
        distributions[field] = stages
    return {"selected_instances": len(selected), "verbalized_instances": len(verbalized),
            "accepted_instances": len(accepted), "generated_formulations": len(alternatives),
            "accepted_formulations": len(accepted_variants), "distributions": distributions}

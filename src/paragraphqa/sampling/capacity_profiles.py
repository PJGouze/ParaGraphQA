"""Profile verified reference populations, scoped to explicitly selected templates."""
from collections import Counter
from dataclasses import asdict, dataclass
from time import perf_counter

from ..snapshot_identity import fields, require_same
from ..configuration import positive_integer
from ..patterns.model import decode_term
from ..templates.capacity import count_status, select_tuples
from ..templates.compilation import UnsupportedCompilation, compile_template
from ..templates.instance_model import instance_id, term_key
from ..templates.instantiation import InstantiationConfig, _term_portability, discover_parameters
from ..templates.model import Template
from ..templates.negatives import NegativePolicy, generate_negatives
from ..templates.reference import ReferenceBudget, _rss_bytes, instantiate_reference
from ..validation import Matcher
from rdflib import Variable

DIMENSIONS = ("family_id", "directed_topology_id", "undirected_topology_id", "semantic_pattern_id",
              "template_id", "ga_bin", "answerability", "answer_arity")


@dataclass(frozen=True)
class ProfileConfig:
    max_positive_references: int = 64
    max_negative_parents: int = 4
    seed: int = 0
    negative_strategy: str = "random"
    screening_limit: int = 256

    def __post_init__(self):
        positive_integer(self.max_positive_references, "max_positive_references")
        positive_integer(self.max_negative_parents, "max_negative_parents")
        positive_integer(self.screening_limit, "screening_limit")
        if type(self.seed) is not int or self.negative_strategy not in ("random", "joint_guided"):
            raise ValueError("Invalid profiling seed or negative strategy")


def verified(record):
    checks = record.get("verification", {})
    graph = record.get("answer_graph", {})
    answers = record.get("answers")
    triples = graph.get("triples")
    return (record.get("schema_version") == "0.3.0" and record.get("reference_complete") is True
            and checks.get("status") == "verified"
            and all(checks.get(name) is True for name in (
                "source_answers_equal", "graph_answers_equal", "witness_union_equal",
                "source_contains_graph", "size_matches"))
            and all(record.get("completeness", {}).get(stage) == "exact"
                    for stage in ("search", "answers", "answer_graph"))
            and graph.get("exhaustive") is True and graph.get("scope") == record.get("graph_fingerprint")
            and isinstance(triples, list) and graph.get("triple_count") == len(triples)
            and isinstance(answers, list) and record.get("answerability") ==
            ("positive" if answers and triples else "verified_negative" if not answers and not triples else None))


def template_features(template):
    return {**template.pattern.topology_ids(),
            "semantic_pattern_id": template.pattern.ids(lexical_tiebreak=True)["semantic_pattern_id"],
            "template_id": template.template_id, "answer_arity": len(template.answer_variables)}


def population_row(record, template):
    return {"instance": record, "features": template_features(template)}


def _portable(kg, template, parameters, record):
    try:
        compiled = compile_template(template, parameters)
    except UnsupportedCompilation:
        return "ineligible"
    answers = {tuple(map(decode_term, row)) for row in record["answers"]}
    if any(_term_portability(term) != "portable" for row in answers for term in row):
        return "ineligible"
    try:
        observed = {tuple(row) for row in kg.graph.query(compiled.answer_query)}
    except (ValueError, KeyError, TypeError):
        return "unknown"
    return "portable" if observed == answers else "unknown"


def profile_template(kg, template, config=None, discovery=None, reference=None, *,
                     negative_policy=None, universe=None, matcher=None, measure=False):
    """Cover an observed positive prefix and a finite, explicitly scoped negative policy."""
    config = config or ProfileConfig()
    discovery = discovery or InstantiationConfig()
    reference = reference or ReferenceBudget()
    matcher = matcher or Matcher(kg.graph)
    started = perf_counter()
    found = discover_parameters(kg, template, discovery, matcher=matcher)
    distinct = {}
    snapshot = kg.metadata["graph_sha256"]
    for row in sorted(found["tuples"], key=lambda row: tuple(map(term_key, row))):
        parameters = dict(zip(found["variables"], row))
        distinct.setdefault(instance_id(template, parameters, snapshot), parameters)
    keys = select_tuples(sorted(distinct), config.max_positive_references, "sample_distinct", config.seed)
    records, exclusions, accepted, portability = [], Counter(), [], Counter()
    for key in keys:
        bound = distinct[key]
        row = instantiate_reference(kg, template, bound, reference, matcher=matcher, measure=measure)
        if not verified(row) or row["answerability"] != "positive":
            exclusions["unverified_positive"] += 1
            continue
        accepted.append(bound)
        status = _portable(kg, template, bound, row)
        portability[status] += 1
        records.append({**population_row(row, template), "portability": status})
    positives_complete = found["exhaustive"] and len(distinct) == len(accepted)
    exclusions["positive_reference_limit"] = len(distinct) - len(keys)
    negatives = None
    negative_capacity = count_status(0)
    negative_portability = Counter()
    if negative_policy is not None:
        parents = accepted[:config.max_negative_parents]
        negatives = generate_negatives(
            kg, template, parents, negative_policy, reference, universe=universe, measure=measure,
            joint_observations=found["tuples"] if config.negative_strategy == "joint_guided" else None,
            screening_limit=config.screening_limit,
        )
        for candidate in negatives["candidates"]:
            if candidate["status"] == "verified_negative":
                row = candidate["instance"]
                bound = {Variable(v): decode_term(t) for v, t in row["parameters"].items()}
                status = _portable(kg, template, bound, row)
                negative_portability[status] += 1
                records.append({**population_row(row, template), "portability": status})
            else:
                exclusions["negative_" + candidate["status"]] += 1
        cap = negatives["negative_capacity"]
        negative_capacity = count_status(cap["observed"], cap["status"] == "exact")
    # Negative capacity is exact only for the report's explicit parent cohort.
    complete = positives_complete and (negatives is None or negative_capacity["status"] == "exact")
    histograms = {}
    for kind in ("positive", "verified_negative"):
        subset = [row["instance"] for row in records if row["instance"]["answerability"] == kind]
        exact = positives_complete if kind == "positive" else negative_capacity["status"] == "exact"
        histograms[kind] = {
            "status": count_status(len(subset), exact)["status"],
            "ga_triples": dict(sorted(Counter(str(row["answer_graph"]["triple_count"]) for row in subset).items())),
            "answer_cardinality": dict(sorted(Counter(str(row["counts"]["answer_tuples"]) for row in subset).items())),
        }
    return {
        **fields(kg.metadata),
        "template_id": template.template_id, "graph_fingerprint": snapshot, "features": template_features(template),
        "configuration": {"profile": asdict(config), "discovery": asdict(discovery), "reference": asdict(reference)},
        "positive_formal": count_status(len(distinct), found["exhaustive"]),
        "negative_formal": negative_capacity,
        "positive_portable": count_status(portability["portable"], positives_complete and not portability["unknown"]),
        "negative_portable": count_status(negative_portability["portable"],
                                          negative_capacity["status"] == "exact" and not negative_portability["unknown"]),
        "portable": count_status(portability["portable"] + negative_portability["portable"],
                                 complete and not (portability["unknown"] or negative_portability["unknown"])),
        "portable_scope": "verified_instances_with_lossless_sparql_in_declared_population",
        "verified_references": count_status(len(records), complete), "population_complete": complete,
        "negative_requested": negatives is not None, "histograms": histograms, "records": records,
        "exclusions": dict(exclusions + Counter()), "negative_report": negatives,
        "discovery": {"exhaustive": found["exhaustive"], "stop_reason": found["stop_reason"]},
        **({"costs": {"seconds": perf_counter() - started, "process_peak_rss_bytes": _rss_bytes()}} if measure else {}),
    }


def profile_catalogue(kg, templates, identifiers, config=None, discovery=None, reference=None, *,
                      negative_policy=None, measure=False):
    require_same(templates.document, kg.metadata)
    if templates.document["graph_sha256"] != kg.metadata["graph_sha256"]:
        raise ValueError("Template catalogue belongs to a different snapshot")
    identifiers = sorted(set(identifiers))
    matcher = Matcher(kg.graph)
    rows = [profile_template(kg, Template.from_document(templates.inspect(key)["template"]),
                             config, discovery, reference, matcher=matcher,
                             negative_policy=negative_policy, measure=measure) for key in identifiers]
    return {"schema_version": "0.4.0", "scope": {**fields(kg.metadata), "graph_fingerprint": kg.metadata["graph_sha256"],
            "template_ids": identifiers, "complete": bool(rows) and all(row["population_complete"] for row in rows)},
            "profiles": rows}

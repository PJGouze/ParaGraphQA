"""Profile a native ParaGraphQA supervision export using local artifacts."""
import argparse
from collections import Counter, defaultdict, deque
from dataclasses import replace
from hashlib import sha256
import json
from math import exp, isfinite, log
from pathlib import Path
import tempfile
from time import monotonic, process_time

import paragraphqa
from paragraphqa.dataset import loads
from paragraphqa.dataset.contexts import decode_rows
from paragraphqa.dataset.resume import bounded_bytes
from paragraphqa.patterns.model import decode_term
from paragraphqa.sampling.capacity_composer import fingerprint
from paragraphqa.sampling.capacity_profiles import template_features
from paragraphqa.snapshot_identity import fields, identity as canonical_identity, require_same
from paragraphqa.templates import Template
from paragraphqa.templates.compilation import check_parameters
from paragraphqa.templates.instance_model import instance_id
from paragraphqa.templates.reference import ReferenceBudget, instantiate_reference
from paragraphqa.verbalisation.lexicon import key
from paragraphqa.verbalisation.semantic import ParseIssue, construct_frame, label_cache
from paragraphqa.verbalisation.workflow import vocabulary_for
from rdflib import URIRef, Variable

from preloaded import checked_reference, linux_worker

VERSION = "1.0.0"
DEFAULT_RADAR = {f"D{i:02}": {"scale": k, "offset": offset}
                 for i, (k, offset) in enumerate(((4, 0), (15, 1), (15, 1),
                                                 (16, 0), (2, 1), (32, 0)), 1)}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def ratio(num, den):
    return num / den if den else None


def mean(values):
    return ratio(sum(values), len(values))


def distribution(values, statistic=mean):
    counts = Counter(values)
    return {"value": statistic(values), "eligible": len(values), "measured": len(values),
            "coverage": ratio(len(values), len(values)),
            "distribution": dict(sorted(counts.items()))}


def hill(values):
    if not values:
        return None
    frequencies = [n / len(values) for n in Counter(values).values()]
    return exp(-sum(p * log(p) for p in frequencies))


def group_exports(sources):
    refs, forms, contexts = {}, {}, {}
    counts = Counter()
    snapshot_modes = {}
    for rows, config, full in sources:
        config_id = fingerprint(config) if config is not None else None
        for row in rows:
            counts["rows"] += 1
            meta = row["metadata"]
            ref = row["snapshot"], meta["instance_id"]
            initial = snapshot_modes.setdefault(ref[0], row)
            require_same(initial, row)
            form = ref, meta["formulation_id"]
            formal = {k: row[k] for k in ("Eq", "Ea", "Ga")}
            formal.update({k: meta[k] for k in ("template", "answer_columns", "reference_sha256",
                                                "template_id", "answerability")})
            require(refs.setdefault(ref, (row, formal))[1] == formal, "Contradictory reference lineage")
            language = row["q"], meta["aliases"]
            require(forms.setdefault(form, (row, language))[1] == language, "Contradictory formulation lineage")
            if "Gq" in row:
                index = meta["context_index"]
                detail = meta.get("context", {})
                requested = detail.get("requested")
                if config is not None:
                    sizes = config.get("sizes")
                    require(isinstance(sizes, list) and type(index) is int and 0 <= index < len(sizes)
                            and requested == sizes[index], "Context configuration or size stratum differs")
                slot = ref, config_id, "explicit", index
                triples = decode_rows(row["Gq"])
                target, deficit = detail.get("target"), detail.get("deficit")
                if target is not None or deficit is not None:
                    require(type(target) is int and type(deficit) is int and deficit >= 0
                            and target - len(triples) == deficit, "Invalid native context size diagnostics")
                entry = requested, triples, config, target, deficit
            elif full:
                slot = ref, config_id, "full_snapshot", None
                entry = None, None, config, None, None
            else:
                counts["no_context_rows"] += 1
                continue
            require(contexts.setdefault(slot, entry) == entry, "Contradictory context variant")
    return refs, forms, contexts, counts


def parsed_reference(identity, row):
    meta = row["metadata"]
    template = Template.from_document(meta["template"])
    params = {Variable(k): decode_term(v) for k, v in row["Eq"].items()}
    check_parameters(template, params)
    native = template_features(template)
    require(meta["template_id"] == template.template_id
            and meta["answer_columns"] == list(map(str, template.answer_variables))
            and identity[1] == instance_id(template, params, identity[0]),
            "Invalid formal reference identity")
    for field in ("semantic_pattern_id", "directed_topology_id", "topology_identity_version"):
        require(meta[field] == native[field], f"Unsupported or contradictory {field}")
    return template, params


def inverse_candidates(parser, surface, role):
    try:
        candidate = parser.resolve(surface, role)
    except ParseIssue as error:
        if str(error) == "ambiguous_entity":
            return parser.labels[role][key(surface)]
        return set()
    return {candidate}


def lexical_profile(forms, parsed, kg, lexical):
    counters = Counter()
    diagnostic = Counter()
    sizes = Counter()
    parser = label_cache(vocabulary_for(kg.graph, kg.ontology.graph if kg.ontology else None,
                                        lexical["configuration"])) if kg is not None and lexical is not None else None
    for (identity, _), (row, _) in forms.items():
        trace = row["metadata"]["aliases"]
        require(trace["version"] == "14e-aliases-v1", "Unsupported lexical trace version")
        entries = trace["entries"]
        c = counters
        c["candidate_mentions"] += len(entries)
        if not entries:
            c["formulations_without_entries"] += 1
        if parser is None or identity[0] != kg.metadata["graph_sha256"]:
            c["missing_lexical_lineage"] += len(entries)
            continue
        template, params = parsed[identity]
        _, rebuilt = construct_frame(template, params, parser.lexicon)
        if entries != rebuilt:
            c["trace_mismatch"] += len(entries)
            continue
        for entry in entries:
            role = entry["role"]
            expected = decode_term(entry["term"])
            candidates = inverse_candidates(parser, entry["label"], role)
            if expected not in candidates:
                c["unresolved" if not candidates else "target_absent"] += 1
            else:
                c["eligible"] += 1
                c["ambiguous"] += len(candidates) > 1
                sizes[len(candidates)] += 1
            alias = parser.lexicon.unqualified_label(expected, role) if isinstance(expected, URIRef) else None
            if alias is not None:
                diagnostic["candidate_mentions"] += 1
                alternatives = inverse_candidates(parser, alias, role)
                if expected in alternatives:
                    diagnostic["eligible"] += 1
                    diagnostic["ambiguous"] += len(alternatives) > 1
                else:
                    diagnostic["unresolved"] += 1
    def report(counts):
        return {**counts, "eligible": counts["eligible"], "measured": counts["eligible"],
                "ambiguous": counts["ambiguous"], "coverage": ratio(counts["eligible"], counts["candidate_mentions"]),
                "value": ratio(counts["ambiguous"], counts["eligible"])}
    return {**report(counters), "distribution": dict(sorted(sizes.items())),
            "unqualified_alias_diagnostic": report(diagnostic)}


def omit(values, index):
    return values[:index] + values[index + 1:]


def deletion_candidates(template):
    pattern = template.pattern
    for kind, values in (("relation", pattern.triples), ("type", pattern.types),
                         ("pattern_guard", pattern.guards), ("additional_guard", template.effective_constraints)):
        for i in range(len(values)):
            try:
                if kind == "relation":
                    variant = replace(template, pattern=replace(pattern, triples=omit(values, i)))
                elif kind == "type":
                    variant = replace(template, pattern=replace(pattern, types=omit(values, i)),
                                      type_provenance=omit(template.type_provenance, i))
                elif kind == "pattern_guard":
                    variant = replace(template, pattern=replace(pattern, guards=omit(values, i)),
                                      guard_provenance=omit(template.guard_provenance, i))
                else:
                    variant = replace(template, effective_constraints=omit(values, i))
            except ValueError:
                variant = None
            yield kind, i, variant


def compare_projection(original, variant, record, expected):
    require(record["answer_variables"] == list(map(str, variant.answer_variables)), "Worker columns differ")
    permutation = [variant.answer_variables.index(v) for v in original.answer_variables]
    observed = {tuple(row[i] for i in permutation) for row in decode_rows(record["answers"])}
    require(expected <= observed, "Deletion lost an original tuple after column alignment")
    return "changed" if observed != expected else "unchanged"


def summarise_necessity(tallies):
    groups = [c for c in tallies.values() if c["admissible"]]
    pooled = Counter()
    for counts in tallies.values():
        pooled.update(counts)
    def rate(c):
        return ratio(c["changed"], c["changed"] + c["unchanged"])
    def bounds(c):
        n = c["admissible"]
        return [ratio(c["changed"], n), ratio(n - c["unchanged"], n)]
    decided = [v for c in groups if (v := rate(c)) is not None]
    return {"value": mean(decided), "macro": {"value": mean(decided), "decided_references": len(decided),
            "eligible_references": len(groups),
            "bounds": [mean([bounds(c)[i] for c in groups]) for i in range(2)]},
            "micro": {"value": rate(pooled), "bounds": bounds(pooled)},
            "eligible": pooled["admissible"], "measured": pooled["changed"] + pooled["unchanged"],
            "unknown": pooled["admissible"] - pooled["changed"] - pooled["unchanged"],
            "distribution": dict(sorted(pooled.items())),
            "references_without_admissible_deletion": len(tallies) - len(groups)}


def round_robin_jobs(queues, seed):
    """Yield one deletion per reference per pass, with a sealed order."""
    ordered = sorted(queues, key=lambda ref: (fingerprint([seed, "reference", ref]), ref))
    active = deque(deque(queues[ref]) for ref in ordered if queues[ref])
    while active:
        queue = active.popleft()
        yield queue.popleft()
        if queue:
            active.append(queue)


def necessity(refs, parsed, kg, options):
    limit = options["sample_per_reference"]
    seed = options["seed"]
    mode = options["mode"]
    schedule = options.get("schedule", "ranked")
    job_limit = options["max_jobs"]
    require(schedule in ("ranked", "round_robin") and (schedule != "round_robin" or mode == "exhaustive"),
            "Round-robin scheduling requires exhaustive D08 enumeration")
    require(mode in ("disabled", "exhaustive", "sampled") and type(limit) is int and limit > 0
            and type(seed) is int and (job_limit is None or
            type(job_limit) is int and job_limit >= 0)
            and type(options["as_mib"]) is int and options["as_mib"] > 0
            and all(isfinite(options[k]) and options[k] > 0 for k in ("worker_seconds", "wall_seconds")),
            "Invalid necessity configuration")
    budget = ReferenceBudget.from_dict(options["native_budget"])
    tallies = {identity: Counter() for identity in refs}
    kinds = defaultdict(Counter)
    statuses = Counter()
    queues = {}
    deadline = monotonic() + options["wall_seconds"]
    for identity, (template, _) in parsed.items():
        candidates = []
        for kind, i, variant in deletion_candidates(template):
            tally = tallies[identity]
            tally["candidate_deletions"] += 1
            kinds[kind]["candidates"] += 1
            if variant is None:
                tally["inadmissible"] += 1
                kinds[kind]["inadmissible"] += 1
                continue
            tally["admissible"] += 1
            kinds[kind]["admissible"] += 1
            candidates.append((fingerprint([seed, identity, kind, i]), identity, kind, variant))
        candidates.sort(key=lambda job: job[0])
        if mode == "sampled":
            for _, _, kind, _ in candidates[limit:]:
                statuses["unsampled"] += 1
                kinds[kind]["unsampled"] += 1
            candidates = candidates[:limit]
        queues[identity] = candidates

    if schedule == "round_robin":
        work = round_robin_jobs(queues, seed)
    else:
        work = sorted((job for queue in queues.values() for job in queue), key=lambda job: job[0])
    worker_wall = worker_cpu = 0.0
    peak = attempts = 0
    selected_jobs = []
    for job_key, identity, kind, variant in work:
        remaining = deadline - monotonic()
        if mode == "disabled":
            state = "disabled"
        elif kg is None or kg.metadata["graph_sha256"] != identity[0]:
            state = "missing_snapshot"
        elif job_limit is not None and attempts >= job_limit:
            state = "job_budget"
        elif remaining <= 0:
            state = "wall_budget"
        else:
            attempts += 1
            selected_jobs.append(job_key)
            original, params = parsed[identity]
            with tempfile.TemporaryDirectory(prefix="paragraphqa-d08-") as directory:
                outcome = linux_worker(lambda: instantiate_reference(kg, variant, params, budget),
                                       Path(directory) / "worker", min(remaining, options["worker_seconds"]),
                                       options["as_mib"] * 1024**2)
            worker_wall += outcome["wall_seconds"]
            worker_cpu += outcome["cpu_seconds"]
            peak = max(peak, outcome["peak_rss_kib"])
            state, record = checked_reference(outcome, kg, variant, params)
            if record is not None:
                require_same(record, kg.metadata)
                state = compare_projection(original, variant, record, decode_rows(refs[identity][0]["Ea"]))
            del outcome
        statuses[state] += 1
        kinds[kind][state] += 1
        tallies[identity][state] += 1
    for counts in tallies.values():
        counts["unknown"] = counts["admissible"] - counts["changed"] - counts["unchanged"]
    return {**summarise_necessity(tallies), "statuses": dict(sorted(statuses.items())),
            "by_constraint_kind": dict(sorted(kinds.items())),
            "attempted_jobs_sha256": fingerprint(selected_jobs),
            "per_reference_counts": [{"reference_key": fingerprint(identity), **counts}
                                     for identity, counts in sorted(tallies.items())],
            "cost": {"worker_calls": attempts, "worker_wall_seconds": worker_wall,
                     "worker_cpu_seconds": worker_cpu, "max_individual_worker_rss_kib": peak}}


def context_profile(contexts, refs, kg, absent):
    values = defaultdict(list)
    metadata = {}
    statuses = Counter()
    sizes, deficits = defaultdict(Counter), defaultdict(Counter)
    by_stratum = defaultdict(Counter)
    graph = kg.graph if kg is not None else None
    for (identity, config_id, kind, index), (requested, triples, config, target, deficit) in contexts.items():
        stratum = fingerprint([config_id, kind, requested, index])
        metadata[stratum] = {"configuration_sha256": config_id, "configuration": config,
                             "mode": kind, "requested_size": requested, "index": index}
        matching = graph is not None and identity[0] == kg.metadata["graph_sha256"]
        evidence = decode_rows(refs[identity][0]["Ga"])
        if kind == "explicit" and config_id is None:
            state = "missing_configuration"
        elif kind == "full_snapshot" and not matching:
            state = "missing_snapshot"
        else:
            effective = graph if kind == "full_snapshot" else triples
            require(all(t in effective for t in evidence), "Context omitted evidence")
            if matching:
                require(all(t in graph for t in triples or ()), "Context contains triples outside source")
            state = "measured" if len(effective) else "undefined_empty_context"
            sizes[stratum][len(effective)] += 1
            if target is not None:
                deficits[stratum][deficit] += 1
            if state == "measured":
                fraction = (len(effective) - len(evidence)) / len(effective)
                values[stratum].append((len(effective), fraction))
                if not matching:
                    by_stratum[stratum]["unverified_source_membership"] += 1
        statuses[state] += 1
        by_stratum[stratum][state] += 1
    strata = []
    for stratum, meta in sorted(metadata.items()):
        entries = values[stratum]
        strata.append({**meta, "key": stratum, **distribution([fraction for _, fraction in entries]),
                       "eligible": sum(sizes[stratum].values()),
                       "coverage": ratio(len(entries), sum(sizes[stratum].values())),
                       "effective_sizes": dict(sorted(sizes[stratum].items())),
                       "deficits": dict(sorted(deficits[stratum].items())),
                       "statuses": dict(by_stratum[stratum])})
    return {"value": strata[0]["value"] if len(strata) == 1 else None,
            "references_without_context": len(refs.keys() - {slot[0] for slot in contexts}),
            "eligible": sum(s["eligible"] for s in strata), "measured": statuses["measured"],
            "variants": len(contexts), "rows_without_context": absent,
            "statuses": dict(statuses), "strata": strata}


def radar(metrics, settings):
    require(set(settings) == set(DEFAULT_RADAR), "Configure D01–D06 radar scales and offsets")
    values = {}
    for name, metric in metrics.items():
        value = metric["value"]
        if name in settings:
            scale, offset = settings[name]["scale"], settings[name]["offset"]
            require(isfinite(scale) and scale > 0 and isfinite(offset), "Invalid radar parameters")
            if value is not None:
                distance = max(0, value - offset)
                value = distance / (distance + scale)
        values[name] = value
    return {"transform": "max(0,value-offset)/(max(0,value-offset)+scale); D07-D09 identity",
            "parameters": settings, "values": values,
            "D09_by_stratum": {s["key"]: s["value"] for s in metrics["D09"]["strata"]}}


def profile(sources, kg, lexical, options, settings=DEFAULT_RADAR):
    start, cpu = monotonic(), process_time()
    refs, forms, contexts, counts = group_exports(sources)
    if kg is not None:
        for _, (row, _) in refs.items():
            require_same(row, kg.metadata)
            require(row["snapshot"] == kg.metadata["graph_sha256"], "Supervision snapshot fingerprint mismatch")
    parsed = {ident: parsed_reference(ident, row) for ident, (row, _) in sorted(refs.items())}
    columns = [[] for _ in range(6)]
    for identity, (row, _) in sorted(refs.items()):
        template, _ = parsed[identity]
        values = (len(template.pattern.triples), row["metadata"]["semantic_pattern_id"],
                  row["metadata"]["directed_topology_id"], len(decode_rows(row["Ea"])),
                  len(template.answer_variables), len(decode_rows(row["Ga"])))
        for column, value in zip(columns, values):
            column.append(value)
    metrics = {f"D{i:02}": distribution(values, hill if i in (2, 3) else mean)
               for i, values in enumerate(columns, 1)}
    costs = {"D01_D06": {"wall_seconds": monotonic() - start, "parent_cpu_seconds": process_time() - cpu}}
    for name, compute in (
        ("D07", lambda: lexical_profile(forms, parsed, kg, lexical)),
        ("D08", lambda: necessity(refs, parsed, kg, options)),
        ("D09", lambda: context_profile(contexts, refs, kg, counts["no_context_rows"])),
    ):
        start, cpu = monotonic(), process_time()
        metrics[name] = compute()
        metrics[name].setdefault("coverage", ratio(metrics[name]["measured"], metrics[name]["eligible"]))
        costs[name] = {"wall_seconds": monotonic() - start, "parent_cpu_seconds": process_time() - cpu,
                       **metrics[name].pop("cost", {})}
    return {"schema_version": VERSION, "engine_version": paragraphqa.__version__,
            "counts": {"rows": counts["rows"], "references": len(refs), "formulations": len(forms),
                       "context_variants": len(contexts)},
            "metrics": metrics, "radar": radar(metrics, settings), "costs": costs}


DEFAULT_EXECUTION = {"mode": "disabled", "seed": 42, "sample_per_reference": 2, "max_jobs": 100,
                     "worker_seconds": 5, "wall_seconds": 120, "as_mib": 1024,
                     "native_budget": {"search": {"seconds": 2}, "oracle_seconds": 2}}


def run(config_path, output):
    require(paragraphqa.__version__ in {"0.1.8", "0.1.9"}, "Use ParaGraphQA 0.1.8 or 0.1.9")
    require(not output.exists(), "Use a fresh output filename")
    base = config_path.parent
    started, cpu = monotonic(), process_time()
    config_data = bounded_bytes(config_path)
    config = json.loads(config_data)
    sources, lineage = [], []
    limit = config.get("max_input_bytes", 256 * 1024**2)
    require(type(limit) is int and limit > 0, "Invalid input byte limit")
    for source in config["sources"]:
        path = base / source["supervision"]
        data = bounded_bytes(path, limit)
        digest = sha256(data).hexdigest()
        rows = loads(data, "jsonl")
        ctx = None
        manifest_digest = None
        if "manifest" in source:
            manifest_bytes = bounded_bytes(base / source["manifest"], limit)
            manifest_digest = sha256(manifest_bytes).hexdigest()
            manifest = json.loads(manifest_bytes)
            require(manifest["files"]["supervision.jsonl"]["sha256"] == digest
                    and manifest["records"] == len(rows), "Export does not match manifest")
            modes = manifest.get("snapshot_canonicalizations", {})
            require(manifest["snapshots"] == sorted({row["snapshot"] for row in rows}),
                    "Export snapshot inventory differs from manifest")
            for row in rows:
                value = modes.get(row["snapshot"])
                require_same(row, {"canonicalization": value} if value is not None else {})
            ctx = manifest["configuration"].get("contexts")
        full = source.get("full_snapshot_context", False)
        require(type(full) is bool and not (full and any("Gq" in row for row in rows)),
                "Declare full snapshot only for a context-free input")
        sources.append((rows, ctx, full))
        lineage.append({"supervision_sha256": digest, "manifest_sha256": manifest_digest,
                        "full_snapshot_context": full})
    kg = None
    if "snapshot" in config:
        declared = config["snapshot"]
        path = (base / declared["path"]).resolve(strict=True)
        ontology = (base / declared["ontology"]).resolve(strict=True) if "ontology" in declared else None
        kg = paragraphqa.load_kg(path, ontology=ontology,
                                 canonicalization=declared.get("canonicalization", "legacy"))
        require(kg.metadata["graph_sha256"] == declared["graph_sha256"], "Snapshot fingerprint mismatch")
    lexical = config.get("lexical")
    if lexical is not None:
        if kg is not None:
            require_same(lexical, kg.metadata)
        require(kg is not None and lexical["snapshot"] == kg.metadata["graph_sha256"]
                and lexical["ontology_sha256"] == (kg.ontology.metadata["graph_sha256"] if kg.ontology else None),
                "Lexical snapshot or ontology lineage differs")
    options = DEFAULT_EXECUTION | config.get("necessity", {})
    input_cost = {"wall_seconds": monotonic() - started, "parent_cpu_seconds": process_time() - cpu}
    result = profile(sources, kg, lexical, options, config.get("radar", DEFAULT_RADAR))
    result["costs"]["input_validation"] = input_cost
    result["provenance"] = {"config_sha256": sha256(config_data).hexdigest(),
                             "sources": lineage, "snapshot": kg.metadata["graph_sha256"] if kg else None,
                            "snapshot_canonicalization": canonical_identity(kg.metadata) if kg else None,
                            "lexical_sha256": fingerprint(lexical) if lexical is not None else None,
                            "necessity": options}
    with output.open("x", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        file.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.config, args.output)

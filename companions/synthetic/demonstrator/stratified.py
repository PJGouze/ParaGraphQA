"""Stratify bounded native contract exploration over a local pattern catalogue."""
import argparse
from collections import Counter, defaultdict, deque
from dataclasses import asdict
from pathlib import Path
from random import Random

from rdflib import Variable

from paragraphqa import Catalogue
from paragraphqa.catalogue import pattern_from_view
from paragraphqa.dataset.resume import read_json
from paragraphqa.sampling import catalogue_identity
from paragraphqa.templates.catalogue import TemplateCatalogue
from paragraphqa.templates.instance_model import json_bytes
from paragraphqa.templates.role_assignment import RoleConfig, enumerate_orientations, orientation_counts


def explore(catalogue, config, seed, *, families=(), arc_counts=(), arities=()):
    if not config.multivariable or config.policy != "exhaustive_bounded":
        raise ValueError("Stratification requires native bounded multivariable enumeration")
    indexed = {}
    seen = set()
    for entry in catalogue.document["patterns"]:
        sid = entry["identifiers"]["semantic_pattern_id"]
        if sid in seen:
            raise ValueError("Duplicate source semantic pattern ID")
        seen.add(sid)
        family = entry["topology"]["family"]
        pattern = pattern_from_view(entry["graph"])
        arcs = len(pattern.triples)
        if (families and family not in families) or (arc_counts and arcs not in arc_counts):
            continue
        variables = {t for triple in pattern.triples + pattern.types for t in triple if isinstance(t, Variable)}
        indexed[sid] = entry, pattern, (family, arcs, len(variables))

    rng = Random(seed)
    strata = defaultdict(list)
    for sid, (_, _, key) in sorted(indexed.items()):
        strata[key].append(sid)
    strata_order = sorted(strata)
    rng.shuffle(strata_order)
    for patterns in strata.values():
        rng.shuffle(patterns)
    queues = {k: deque(strata[k]) for k in strata_order}
    spent, sources, compatible, all_ids = Counter(), {}, {}, set()
    totals = Counter()
    for _, _, key in indexed.values():
        theoretical, eligible = orientation_counts(key[2], config)
        totals.update(theoretical=theoretical, eligible=eligible)
    while queues and totals["examined"] < config.max_assignments and len(sources) < config.max_patterns:
        key = min(queues, key=spent.__getitem__)
        sid = queues[key].popleft()
        if not queues[key]:
            del queues[key]
        entry, pattern, _ = indexed[sid]
        native = enumerate_orientations(
            pattern, config, evidence=entry["evidence"], observed=entry["observed_profiles"],
            support_status=entry["validation"]["support_status"],
            type_provenance=(f"source:{sid}",) * len(pattern.types),
            guard_provenance=(f"source:{sid}",) * len(pattern.guards),
            assignment_budget=config.max_assignments - totals["examined"])
        stats = native["statistics"]
        spent[key] += stats["examined"]
        totals.update({k: stats[k] for k in ("examined", "invalid", "duplicates")})
        candidates = native["candidates"]
        sources[sid] = {"identifiers": {**entry["identifiers"], **pattern.topology_ids()}, "family": key[0],
                        "profiles": native["profiles"], "provenance": entry["provenance"], "statistics": stats,
                        "error": None, "decisions": dict(Counter(c.decision for c in candidates))}
        for candidate in candidates:
            all_ids.add(candidate.identifier)
            if candidate.compilation == "supported":
                compatible.setdefault(candidate.identifier, (sid, candidate))
    cells = defaultdict(list)
    for cid, (sid, candidate) in sorted(compatible.items()):
        family, arcs, _ = indexed[sid][2]
        arity = len(candidate.template.answer_variables)
        if not arities or arity in arities:
            cells[family, arcs, arity].append(cid)
    cell_order = sorted(cells)
    rng.shuffle(cell_order)
    for cell in cells.values():
        rng.shuffle(cell)
    counts, retained_cells, entries = Counter(), Counter(), []
    topology = {"directed_topology_id": set(), "undirected_topology_id": set()}
    excluded_per_pattern = 0
    while cells and len(entries) < config.max_templates:
        for key in cell_order:
            if key not in cells:
                continue
            candidates = [cid for cid in cells[key] if counts[compatible[cid][0]] < config.max_per_pattern]
            if not candidates:
                excluded_per_pattern += len(cells.pop(key))
                continue
            cid = min(candidates, key=lambda x: counts[compatible[x][0]])
            cells[key].remove(cid)
            sid, candidate = compatible[cid]
            counts[sid] += 1
            retained_cells[key] += 1
            for field, identities in topology.items():
                identities.add(sources[sid]["identifiers"][field])
            document = candidate.template.to_document()
            document["provenance"] = {"assignment": "automatic", "representative_source": sid}
            entries.append({"template": document, "source": sid, "portability": candidate.portability,
                            "ranking": candidate.ranking, "routes": [{"source": sid, **candidate.diagnostic()}]})
            if len(entries) == config.max_templates:
                break
    excluded_arity = sum(len(c.template.answer_variables) not in arities for _, c in compatible.values()) if arities else 0
    for cell in cells.values():
        excluded_per_pattern += sum(counts[compatible[cid][0]] >= config.max_per_pattern for cid in cell)
    totals.update(canonical=len(all_ids), selected=len(entries), compatible=len(compatible),
                  canonical_duplicates=totals["examined"] - totals["invalid"] - len(all_ids))
    truncation = {"motif_limit": bool(queues) and len(sources) == config.max_patterns,
                  "assignment_limit": totals["examined"] == config.max_assignments and
                  totals["examined"] < totals["eligible"],
                  "unexamined_eligible": totals["eligible"] - totals["examined"], "per_pattern_limit": excluded_per_pattern,
                  "catalogue_limit": len(compatible) - excluded_arity - len(entries) - excluded_per_pattern}
    for key in ("theoretical", "eligible", "examined", "invalid", "duplicates"):
        totals.setdefault(key, 0)
    document = TemplateCatalogue({"schema_version": "0.2.0", "graph_sha256": catalogue.document["kg"]["graph_sha256"],
                                  "pattern_catalogue_sha256": catalogue_identity(catalogue),
                                  "configuration": asdict(config), "statistics": dict(totals),
                                  "truncation": truncation, "sources": sources, "templates": entries})
    def encoded(counter):
        return {"|".join(map(str, k)): v for k, v in counter.items()}
    report = {"seed": seed, "filters": {"families": list(families), "arc_counts": list(arc_counts), "arities": list(arities)},
              "catalogue_patterns": len(seen), "eligible_patterns": len(indexed),
              "examined_patterns": sum(s["statistics"]["examined"] > 0 for s in sources.values()),
              "assignments_by_family_arcs_variable_ceiling": encoded(spent),
              "retained_by_family_arcs_arity": encoded(retained_cells), "retained_semantic_patterns": len(counts),
              "retained_distinct_topologies": {field: len(ids) for field, ids in topology.items()},
              "retained_parameter_counts": dict(Counter(len(e["template"]["parameter_variables"]) for e in entries)),
              "unused_assignments": config.max_assignments - totals["examined"],
              "retention_deficit": config.max_templates - len(entries), "excluded_by_arity": excluded_arity,
              "requested_arities_without_retention": sorted(set(arities) - {key[2] for key in retained_cells}),
              "statistics": dict(totals), "truncation": truncation, "new_reference_attempts": 0}
    return document, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalogue", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--assignments", type=int, default=16384)
    parser.add_argument("--retention", type=int, default=256)
    parser.add_argument("--max-patterns", type=int, default=256)
    parser.add_argument("--per-pattern", type=int, default=16)
    parser.add_argument("--family", action="append", default=[])
    parser.add_argument("--arcs", type=int, action="append", default=[])
    parser.add_argument("--arity", type=int, action="append", default=[])
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    try:
        if any(value < 1 for value in args.arcs + args.arity):
            raise ValueError("Arc counts and arities must be positive")
        data = read_json(args.catalogue)
        if data["schema_version"] != "0.1.0":
            raise ValueError("Unsupported pattern catalogue version")
        config = RoleConfig(multivariable=True, max_patterns=args.max_patterns, max_assignments=args.assignments,
                            max_templates=args.retention, max_per_pattern=args.per_pattern)
        result, diagnostics = explore(Catalogue(data), config, args.seed, families=args.family,
                                       arc_counts=args.arcs, arities=args.arity)
        args.output.mkdir(mode=0o700)
        result.export(args.output / "templates.json")
        (args.output / "exploration.json").write_bytes(json_bytes(diagnostics))
    except (OSError, ValueError, KeyError) as error:
        parser.exit(2, f"Exploration failed: {error}\n")


if __name__ == "__main__":
    main()

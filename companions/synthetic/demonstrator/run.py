"""Run and check the complete synthetic workflow with installed ParaGraphQA."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from rdflib import Graph

from paragraphqa import __version__, load_kg
from paragraphqa.dataset import evaluation_inputs, loads, resume
from paragraphqa.dataset.contexts import decode_rows
from paragraphqa.evaluation.kgqa import prediction, score

HERE = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_bytes())


def rows(path, evaluation=False):
    return loads(path.read_bytes(), "jsonl", evaluation=evaluation)


def run(output):
    output.mkdir()
    graph_path = HERE / "toy.ttl"

    def command(*args, stdout=None):
        subprocess.run([sys.executable, "-B", *map(str, args)], cwd=output, check=True,
                       stdout=stdout, env=os.environ | {"PYTHONHASHSEED": "42"})

    command("-m", "paragraphqa.cli", "extract", "--kg", graph_path, "--output", "catalogue.json")
    catalogue = read(output / "catalogue.json")
    pattern = catalogue["patterns"][0]["identifiers"]["semantic_pattern_id"]
    with (output / "pattern.json").open("w") as inspection:
        command("-m", "paragraphqa.cli", "inspect", "--catalogue", "catalogue.json",
                "--pattern", pattern, stdout=inspection)
    command(HERE / "stratified.py", "--catalogue", "catalogue.json", "--output", "exploration",
            "--assignments", 124, "--retention", 40, "--arcs", 1, "--arity", 1, "--arity", 2, "--seed", 42)
    templates = output / "exploration/templates.json"
    command(HERE / "preloaded.py", "--kg", graph_path, "--catalogue", "catalogue.json",
            "--templates", templates, "--output", "profiled", "--cpus", 1,
            "--wall-seconds", 60, "--worker-seconds", 5, "--seed", 42)
    common = ["--kg", str(graph_path), "--catalogue", str(output / "catalogue.json"),
              "--templates", str(templates), "--language", str(HERE / "resume-language.json")]
    command("-m", "paragraphqa.dataset.resume", "seal-population", *common,
            "--population", "profiled/population.json", "--output", "population", "--gzip")
    common += ["--population", str(output / "population")]
    command("-m", "paragraphqa.dataset.resume", "qualify", *common, "--output", "admission", "--gzip")

    # Run the public validate-first entry point with any backend invocation forbidden.
    configurations = (("compose-first", "balanced", "resume-request.json"),
                      ("validate-first", "balanced-reused", "resume-request.json"),
                      ("validate-first", "binary-only", "binary-only.json"),
                      ("validate-first", "infeasible", "infeasible.json"))
    for policy, name, request in configurations:
        options = [policy, *common, "--request", str(HERE / request), "--output", str(output / name),
                   "--context-config", str(HERE / "resume-contexts.json")]
        if policy == "compose-first":
            command("-m", "paragraphqa.dataset.resume", *options)
        else:
            admission = output / "admission"
            with patch.object(resume, "generate", side_effect=AssertionError("Unexpected verbalization")):
                resume.main([*options, "--admission", str(admission)])

    execution = read(output / "profiled/execution.json")
    assert execution["status"] == "completed" and not execution["unknown_or_incomplete"]
    graph = load_kg(graph_path).graph
    source = set(graph)
    summary = {"graph_triples": len(graph), "patterns": len(catalogue["patterns"]),
               "exploration": read(output / "exploration/exploration.json")["statistics"],
               "verification": execution["statuses"], "designs": {}, "scores": {}}
    balanced = []
    binary = []
    for _, name, _ in configurations:
        result = read(output / name / "result.json")
        allocation = result["composition"]
        if name == "infeasible":
            assert allocation["within_verified_pool"] == "infeasible" and result["export_deficit"] == 100
            assert not (output / name / "dataset").exists()
            summary["designs"][name] = {"status": allocation["within_verified_pool"],
                                        "requested": 100, "exported_references": 0}
            continue
        assert allocation["allocation_status"] == "exact" and result["export_deficit"] == 0
        assert result["exported_ids"] == allocation["selected_ids"]
        directory = output / name / "dataset"
        supervision = rows(directory / "supervision.jsonl")
        evaluation = rows(directory / "evaluation.jsonl", evaluation=True)
        assert evaluation == evaluation_inputs(supervision)
        sizes = Counter()
        arities = Counter()
        first = {}
        previous = {}
        for row in supervision:
            metadata = row["metadata"]
            identity = metadata["instance_id"]
            lineage = (row["snapshot"], row["q"], row["Eq"], row["Ea"], row["Ga"],
                       metadata["answer_columns"], metadata["template_id"], metadata["formulation_id"])
            if identity not in first:
                arities[len(metadata["answer_columns"])] += 1
                first[identity] = lineage
            assert first[identity] == lineage
            evidence, context = decode_rows(row["Ga"]), decode_rows(row["Gq"])
            assert previous.get(identity, set()) <= context <= source and evidence <= context
            previous[identity] = context
            local = Graph()
            for triple in context:
                local.add(triple)
            assert set(local.query(metadata["sparql"]["query"])) == decode_rows(row["Ea"])
            details = metadata["context"]
            assert details["target"] - len(context) == details["deficit"]
            sizes[details["requested"], len(context), details["deficit"]] += 1
        assert len(first) == result["exported_reference_count"] == 2
        assert len(supervision) == result["exported_record_count"] == 6
        assert arities == ({2: 2} if name == "binary-only" else {1: 1, 2: 1})
        assert sizes[10, 5, 5] == 2
        summary["designs"][name] = {
            "status": "exact", "references": len(first),
            "formulations": len({r["metadata"]["formulation_id"] for r in supervision}),
            "context_records": len(supervision), "arity_counts": dict(sorted(arities.items())),
            "context_counts": [dict(requested=k[0], effective=k[1], deficit=k[2], records=n)
                               for k, n in sorted(sizes.items())],
            "jsonl_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                            for p in (directory / "supervision.jsonl", directory / "evaluation.jsonl")},
        }
        if name == "binary-only":
            binary = supervision
        if name == "balanced":
            balanced = supervision
        if name == "balanced-reused":
            assert supervision == balanced
            assert summary["designs"][name] == summary["designs"]["balanced"]

    reference = next(row for row in binary if len(row["Ea"]) == 2)
    answers, evidence = decode_rows(reference["Ea"]), decode_rows(reference["Ga"])
    for name, predicted, proof, expected in (
        ("correct_full", answers, evidence, (True, 1, True, 1)),
        ("wrong_full", [], evidence, (False, 1, True, 1)),
        ("correct_empty", answers, [], (True, 0, False, 0)),
        ("correct_partial", answers, decode_rows(reference["Ga"][:1]), (True, 0.5, False, 0.5)),
    ):
        result = score(reference, prediction("answered", predicted, proof), graph)
        actual = (result["exact_match"], result["triples"]["recall"],
                  result["sufficient"], result["joint_evidence_recall"])
        assert actual == expected, (name, actual)
        summary["scores"][name] = dict(zip(
            ("answer_exact", "triple_recall", "semantic_sufficiency", "supported_tuple_recall"), actual))
    summary_path = output / "summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    expected = HERE / "expected-summary.json"
    if summary_path.read_bytes() != expected.read_bytes():
        raise ValueError(f"Scientific output differs from expected. Inspect {summary_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Fresh output directory")
    args = parser.parse_args()
    if __version__ != "0.1.9" or sys.platform != "linux":
        parser.error("Use an installed ParaGraphQA 0.1.9 on Linux")
    run(args.output.resolve())

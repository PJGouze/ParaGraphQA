"""Public construction, partitioning and interchange for F11–F12."""
from dataclasses import asdict
from hashlib import sha256
import json

from rdflib import __version__ as rdflib_version

from ..snapshot_identity import fields, require_same
from ..templates import Template
from .contexts import ContextConfig, Exploration, STRATEGIES
from .formats import FORMATS, dumps, loads
from .partition import POLICIES, TOPOLOGIES, audit, partition
from .records import VERSION, build_records, evaluation_inputs, validate_records


def bundle(records, archives, *, formats=FORMATS, split=None, configuration=None, snapshot_metadata=None):
    """Prepare a verified bundle with independent supervision/evaluation payloads."""
    if not formats or set(formats) - set(FORMATS) or len(formats) != len(set(formats)):
        raise ValueError("Choose one or more distinct export formats")
    files = {}
    report = partition(records, **split) if split else None
    blind = evaluation_inputs(records)
    for evaluation, rows, label in ((False, records, "supervision"), (True, blind, "evaluation")):
        for format in formats:
            data = dumps(rows, format, evaluation=evaluation)
            if loads(data, format, evaluation=evaluation) != rows:
                raise ValueError(f"{label}.{format} round trip changed its records")
            files[f"{label}.{format}"] = data
    for status in ("rejected", "incomplete", "undetermined"):
        files[f"archive-{status}.jsonl"] = b"".join(
            (json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n").encode() for row in archives.get(status, ())
        )
    if report:
        files["partitions.json"] = (json.dumps(report, ensure_ascii=False, sort_keys=True) + "\n").encode()
    manifest = {
        "schema_version": VERSION, "rdflib": rdflib_version, "configuration": configuration or {},
        "snapshots": sorted({r["snapshot"] for r in records}), "records": len(records),
        "formats": list(formats), "split": split,
        "files": {name: {"sha256": sha256(data).hexdigest(), "bytes": len(data)} for name, data in files.items()},
    }
    modes = {row["snapshot"]: fields(row)["canonicalization"] for row in records if fields(row)}
    if snapshot_metadata is not None:
        snapshot = snapshot_metadata["graph_sha256"]
        for row in records:
            if row["snapshot"] == snapshot:
                require_same(row, snapshot_metadata)
        if marker := fields(snapshot_metadata):
            modes[snapshot] = marker["canonicalization"]
    if modes:
        manifest["snapshot_canonicalizations"] = modes
    files["manifest.json"] = (json.dumps(manifest, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode()
    return files, report


def compose(kg, job, configuration):
    """Run the same one-snapshot job from Python, CLI or Dataset Composer."""
    contexts = ContextConfig(**configuration.get("contexts", {}))
    items = [(Template.from_document(row["template"]), row["reference"], row["report"]) for row in job]
    records, archives = build_records(kg, items, contexts)
    return bundle(records, archives, formats=configuration.get("formats", FORMATS),
                  split=configuration.get("split"), configuration={"contexts": asdict(contexts)},
                  snapshot_metadata=kg.metadata)


def register_cli(commands):
    build = commands.add_parser("dataset-build", help="Build and validate a local KGQA dataset bundle")
    for option in ("kg", "job", "config", "output"):
        build.add_argument("--" + option, required=True)
    check = commands.add_parser("dataset-validate", help="Import and validate a dataset export")
    check.add_argument("input")
    check.add_argument("--format", choices=FORMATS, required=True)
    check.add_argument("--evaluation", action="store_true")


def run_cli(args):
    from pathlib import Path
    from ..ingestion import load_kg

    if args.command == "dataset-validate":
        records = loads(Path(args.input).read_bytes(), args.format, evaluation=args.evaluation)
        print(json.dumps({"records": len(records), "schema_version": VERSION}))
        return
    job = json.loads(Path(args.job).read_bytes())
    config = json.loads(Path(args.config).read_bytes())
    files, report = compose(load_kg(args.kg, canonicalization=getattr(args, "canonicalization", "legacy")), job, config)
    output = Path(args.output)
    output.mkdir()
    for name, data in files.items():
        (output / name).write_bytes(data)
    if report is not None:
        print(json.dumps({key: report[key] for key in ("status", "distributions", "deficits", "unassigned")}))

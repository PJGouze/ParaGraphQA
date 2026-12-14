"""Sealed local resume for native verified composition and dataset construction."""
import argparse
from collections import Counter
from dataclasses import asdict
import gzip
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
import zlib

from rdflib import Variable

from .. import Catalogue, __version__, load_kg
from ..patterns.model import decode_term
from ..sampling import catalogue_identity
from ..sampling.capacity_composer import fingerprint
from ..sampling.capacity_profiles import template_features, verified
from ..snapshot_identity import LEGACY_ID, add_argument, fields, identity, require_same
from ..sampling.controlled_composer import compose_verified
from ..templates import Template
from ..templates.instance_model import instance_id, json_bytes
from ..verbalisation.pipeline import PipelineConfig, _variant_id
from ..verbalisation.workflow import ControlledBackend, generate, vocabulary_for
from . import ContextConfig, build_records, bundle, evaluation_inputs, loads

DEFAULT_LIMIT = 256 * 1024**2
SEAL_VERSION = "1.0"


class IncompleteQualification(ValueError):
    """The input does not establish a verdict for every required reference."""


def require(condition, message):
    if not condition:
        raise ValueError(message)


def bounded_bytes(path, limit=DEFAULT_LIMIT):
    """Bound both encoded and expanded local data before parsing JSON."""
    path = Path(path)
    require(type(limit) is int and limit > 0, "Byte limit must be a positive integer")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    require(len(raw) <= limit, "Encoded input exceeds byte limit")
    if path.suffix == ".gz":
        try:
            with gzip.GzipFile(fileobj=BytesIO(raw)) as stream:
                raw = stream.read(limit + 1)
        except (EOFError, OSError, zlib.error) as error:
            raise ValueError("Invalid gzip input") from error
        require(len(raw) <= limit, "Decompressed input exceeds byte limit")
    return raw


def read_json(path, limit=DEFAULT_LIMIT):
    return json.loads(bounded_bytes(path, limit))


def _digest(data):
    return sha256(data).hexdigest()


def _atomic(path, data):
    with NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(data)
            file.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def seal(directory, kind, document, binding, *, compressed=False, limit=DEFAULT_LIMIT):
    """Write an immutable-by-convention local checkpoint and its byte manifest."""
    data = json_bytes(document)
    encoded = gzip.compress(data, mtime=0) if compressed else data
    require(len(data) <= limit and len(encoded) <= limit, "Seal exceeds byte limit")
    path = Path(directory)
    path.mkdir(mode=0o700)
    name = "document.json.gz" if compressed else "document.json"
    manifest = {"schema": SEAL_VERSION, "kind": kind, "binding": binding,
                "file": name, "original_bytes": len(data), "original_sha256": _digest(data)}
    _atomic(path / name, encoded)
    _atomic(path / "manifest.json", json_bytes(manifest))
    return manifest


def unseal(directory, kind, binding, limit=DEFAULT_LIMIT):
    path = Path(directory)
    manifest = read_json(path / "manifest.json", limit)
    previous = manifest["binding"]
    require_same(previous, binding)
    compatible_legacy = (identity(binding) == LEGACY_ID and binding.get("engine_version") == "0.1.8"
                         and previous == {**binding, "engine_version": "0.1.7"})
    require(manifest["schema"] == SEAL_VERSION and manifest["kind"] == kind and
            (previous == binding or compatible_legacy), "Seal kind or input lineage differs")
    name = manifest["file"]
    require(name in ("document.json", "document.json.gz"), "Invalid seal payload name")
    data = bounded_bytes(path / name, limit)
    require(len(data) == manifest["original_bytes"] and _digest(data) == manifest["original_sha256"],
            "Sealed payload fingerprint differs")
    return json.loads(data), manifest["original_sha256"]


def reference_index(population, templates, snapshot, *, snapshot_identity=None):
    """Check native serialized identities without constructing references."""
    require(population["schema_version"] == "0.4.0", "Expected native population 0.4.0")
    scope = population["scope"]
    if snapshot_identity is not None:
        require_same(scope, snapshot_identity)
    profiles = population["profiles"]
    ids = [row["template_id"] for row in profiles]
    require(scope["graph_fingerprint"] == snapshot and len(ids) == len(set(ids)) and
            set(ids) == set(scope["template_ids"]), "Population snapshot or contract scope differs")
    index = {}
    for profile in profiles:
        require_same(scope, profile)
        template = templates[profile["template_id"]]
        features = template_features(template)
        columns = list(map(str, template.answer_variables))
        if "graph_fingerprint" in profile:
            require(profile["graph_fingerprint"] == snapshot, "Profile snapshot differs")
        for member in profile["records"]:
            row = member["instance"]
            require_same(scope, row)
            ident = row["instance_id"]
            require(ident not in index, "Duplicate reference identity")
            require(verified(row) and row["graph_fingerprint"] == snapshot and
                    row["template_id"] == template.template_id and row["answer_variables"] == columns and
                    member["features"] == features, "Reference lineage or ordered columns differ")
            params = {Variable(k): decode_term(v) for k, v in row["parameters"].items()}
            require(instance_id(template, params, snapshot) == ident, "Reference identity differs")
            answers = [tuple(map(decode_term, values)) for values in row["answers"]]
            require(all(len(values) == len(columns) for values in answers) and len(answers) == len(set(answers)),
                    "Answer tuple width or uniqueness differs")
            index[ident] = member
    return index


def admission_index(document, references, config):
    """Index complete automatic reports and distinguish exclusions from missing work."""
    require(document["schema_version"] == "0.5.0", "Expected native linguistic report 0.5.0")
    reports, accepted, counts = {}, {}, Counter()
    for report in document["reports"]:
        lineage = report["lineage"]
        ident = lineage["instance_id"]
        require(ident in references and ident not in reports, "Foreign or duplicate linguistic report")
        member = references[ident]
        row = member["instance"]
        require_same(lineage, row)
        expected = member["features"] | {"instance_id": ident, "snapshot": row["graph_fingerprint"],
                                        "reference_sha256": fingerprint(row)}
        require(report["schema_version"] == "0.5.0" and report["mode"] == "automatic" and
                all(lineage.get(k) == v for k, v in expected.items()), "Linguistic reference lineage differs")
        attempts = report.get("attempts", [])
        if not attempts:
            raise IncompleteQualification("Missing formulation attempts")
        require(len(attempts) <= config.max_attempts, "Attempt budget exceeded")
        emitted = {}
        for n, attempt in enumerate(attempts):
            require(attempt["slot"] == 0 and attempt["attempt"] == n and
                    attempt["seed"] == (config.seed + n) % 2**31 and
                    attempt["generator"] == ControlledBackend.name, "Attempt provenance differs")
            emission = attempt["generation"]
            text = emission.get("text")
            if not text:
                require(n == len(attempts) - 1 and emission["status"] == "unsupported" and
                        emission.get("reason") and "variant_id" not in attempt and "validation" not in attempt,
                        "Contradictory non-emission")
                continue
            if "validation" not in attempt or "decision" not in attempt["validation"]:
                raise IncompleteQualification("Missing attempt verdict")
            require(emission["status"] == "generated" and attempt["variant_id"] == _variant_id(row, text),
                    "Attempt formulation identity differs")
            require(attempt["validation"]["decision"] != "accept" or n == len(attempts) - 1,
                    "Attempts continue after acceptance")
            emitted.setdefault(attempt["variant_id"], []).append(attempt)
        candidates = report.get("candidates", [])
        if {c["id"] for c in candidates} != emitted.keys():
            raise IncompleteQualification("Missing or unexpected candidate verdict")
        require(len(candidates) == len(emitted), "Duplicate formulation identity")
        winner = None
        for candidate in candidates:
            version = emitted[candidate["id"]]
            if any(k not in candidate for k in ("status", "automatic", "validation")):
                raise IncompleteQualification("Missing candidate verdict")
            validation = candidate["validation"]
            status = candidate["status"]
            if status == "pending" or "decision" not in validation:
                raise IncompleteQualification("Unresolved candidate verdict")
            require(status == candidate["automatic"] == validation["decision"] and
                    status in ("accept", "reject", "undetermined") and
                    candidate["attempt_refs"] == [[0, a["attempt"]] for a in version] and
                    all(candidate["text"] == a["generation"]["text"].strip() and
                        validation == a["validation"] for a in version),
                    "Contradictory linguistic verdict or modified text")
            if status == "accept":
                require(winner is None and validation["textual_entailment"]["status"] == "accept" and
                        validation["semantic_parse"]["status"] in ("canonical_identity", "demonstrated_equivalence") and
                        validation["reference_checks"] == [], "Acceptance violates native admission")
                winner = candidate
        if winner:
            accepted[ident] = winner
            counts["accepted"] += 1
        elif attempts[-1]["generation"].get("text"):
            if len(attempts) < config.max_attempts:
                raise IncompleteQualification("Linguistic attempt sequence stopped before its budget")
            counts["rejected" if all(c["status"] == "reject" for c in candidates) else "undetermined"] += 1
        else:
            counts["unsupported"] += 1
        reports[ident] = report
    if reports.keys() != references.keys():
        raise IncompleteQualification("Linguistic qualification does not cover the required population")
    return reports, accepted, dict(counts)


def _filtered(population, accepted):
    return {**population, "profiles": [
        {**profile, "records": [member for member in profile["records"]
                                 if member["instance"]["instance_id"] in accepted]}
        for profile in population["profiles"]]}


def assemble_job(selected, refs, templates, reports, accepted):
    """Reuse the native dataset job shape with exactly one eligible candidate."""
    return [{"template": templates[refs[i]["instance"]["template_id"]].to_document(),
             "reference": refs[i]["instance"],
             "report": {**reports[i], "candidates": [accepted[i]]}}
            for i in selected if i in accepted]


def reconcile(files, selected, refs, accepted, *, contexts=None):
    """Verify both native JSONL views and their ordered formal lineage."""
    rows = loads(files["supervision.jsonl"], "jsonl")
    blind = loads(files["evaluation.jsonl"], "jsonl", evaluation=True)
    require(blind == evaluation_inputs(rows), "Evaluation view differs from its supervision projection")
    sizes = contexts.sizes if contexts is not None else ()
    indices = range(len(sizes)) if sizes else (None,)
    expected = [(ident, index) for ident in selected for index in indices]
    actual = [(row["metadata"]["instance_id"], row["metadata"]["context_index"]) for row in rows]
    require(actual == expected, "Exported reference identities or context variants differ from expected selection")
    require(len({row["id"] for row in rows}) == len(rows), "Duplicate exported record identity")
    for row, (ident, index) in zip(rows, expected, strict=True):
        reference = refs[ident]["instance"]
        require_same(row, reference)
        meta = row["metadata"]
        require((row["q"], meta["formulation_id"]) == (accepted[ident]["text"], accepted[ident]["id"]) and
                (row["Eq"], row["Ea"], row["Ga"], row["snapshot"], meta["template_id"],
                 meta["answer_columns"], meta["reference_sha256"]) ==
                (reference["parameters"], reference["answers"], reference["answer_graph"]["triples"],
                 reference["graph_fingerprint"], reference["template_id"], reference["answer_variables"],
                 fingerprint(reference)), "Exported question or formal lineage differs")
        if index is None:
            require("Gq" not in row and "context" not in meta, "Unexpected context variant")
        else:
            context = meta["context"]
            require(context["requested"] == sizes[index] and
                    context["deficit"] == context["target"] - len(row["Gq"]),
                    "Exported context size or deficit differs")
    return selected


def execute(kg, population, templates, refs, request, config, lexical, *, admission=None, contexts=None):
    """Run native allocation and export. An admission report bypasses generation."""
    require_same(population["scope"], kg.metadata)
    require(population["scope"]["graph_fingerprint"] == kg.metadata["graph_sha256"], "Population snapshot differs")
    contexts = contexts if contexts is not None else ContextConfig()
    require(request.get("formulations_per_instance", 1) == 1, "Resume uses one formulation per reference")
    if admission is not None:
        reports, accepted, counts = admission_index(admission, refs, config)
        population = _filtered(population, accepted)
        if counts.get("undetermined"):
            population = {**population, "scope": {**population["scope"], "complete": False}}
    result = compose_verified([population], request)
    selected = result["selected_ids"]
    require(len(selected) == len(set(selected)), "Composition repeated a reference")
    if not selected and result["allocation_status"] != "exact":
        return result, [], counts if admission is not None else {}, None, {}
    linguistic = None
    if admission is None:
        picked = {i: refs[i] for i in selected}
        linguistic = generate(kg, list(picked.values()), templates, config, ControlledBackend(), lexical=lexical)
        reports, accepted, counts = admission_index(linguistic, picked, config)
    else:
        require(set(selected) <= accepted.keys(), "Validate-first selected a non-admitted reference")
    expected = [i for i in selected if i in accepted]
    job = assemble_job(selected, refs, templates, reports, accepted)
    records, archives = build_records(kg, [(templates[x["reference"]["template_id"]], x["reference"], x["report"])
                                           for x in job], contexts)
    require(not any(archives.values()), "Native export rejected an admitted formulation")
    context_document = asdict(contexts) if contexts.sizes else {"sizes": []}
    files, _ = bundle(records, archives, formats=("jsonl",), configuration={"contexts": context_document},
                      snapshot_metadata=kg.metadata)
    return result, reconcile(files, expected, refs, accepted, contexts=contexts), counts, linguistic, files


def _inputs(args):
    kg = load_kg(args.kg, canonicalization=getattr(args, "canonicalization", "legacy"))
    cat = read_json(args.catalogue, args.max_bytes)
    contract_doc = read_json(args.templates, args.max_bytes)
    require_same(cat["kg"], contract_doc, kg.metadata)
    snapshot = kg.metadata["graph_sha256"]
    require(cat["schema_version"] == "0.1.0" and isinstance(cat["patterns"], list) and
            contract_doc["schema_version"] in ("0.1.0", "0.2.0") and
            cat["kg"]["graph_sha256"] == contract_doc["graph_sha256"] == snapshot and
            catalogue_identity(Catalogue(cat)) == contract_doc["pattern_catalogue_sha256"],
            "RDF, pattern catalogue or contract catalogue lineage differs")
    templates = {}
    for wrapper in contract_doc["templates"]:
        doc = wrapper["template"]
        template = Template.from_document(doc)
        ident = template.template_id
        require(ident not in templates and ident == doc["template_id"] and
                list(map(str, template.answer_variables)) == doc["answer_variables"],
                "Duplicate contract, identity or projection order differs")
        templates[ident] = template
    language = read_json(args.language, args.max_bytes)
    require(set(language) <= {"pipeline", "backend", "lexical"} and
            language.get("backend", {"kind": "controlled"}) == {"kind": "controlled"},
            "Resume only supports the native controlled backend")
    config = PipelineConfig(**({"formulations": 1} | language.get("pipeline", {})))
    require(config.mode == "automatic" and config.formulations == 1, "Resume requires automatic single-formulation mode")
    lexical = language.get("lexical")
    if lexical is not None:
        require(isinstance(lexical, dict), "Expected a lexical configuration object")
        if isinstance(lexical.get("dictionary"), str):
            lexical = {**lexical, "dictionary": read_json(args.language.parent / lexical["dictionary"], args.max_bytes)}
        vocabulary_for(kg.graph, lexical=lexical)
    binding = {**fields(kg.metadata), "engine_version": __version__, "snapshot": snapshot, "catalogue_sha256": fingerprint(cat),
               "contracts_sha256": fingerprint(contract_doc), "language_sha256": fingerprint(
                   {"pipeline": asdict(config), "backend": "controlled", "lexical": lexical})}
    return kg, templates, config, lexical, binding


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("seal-population", "qualify", "compose-first", "validate-first"))
    for name in ("kg", "catalogue", "templates", "language", "population", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    add_argument(parser)
    parser.add_argument("--admission", type=Path)
    parser.add_argument("--request", type=Path)
    parser.add_argument("--context-config", type=Path, help="Native Gq configuration for composition/export")
    parser.add_argument("--max-bytes", type=int, default=DEFAULT_LIMIT)
    parser.add_argument("--gzip", action="store_true", help="Compress new seal payloads")
    args = parser.parse_args(argv)
    try:
        require(not args.output.exists(), "Use a fresh output directory")
        needs_request = args.action in ("compose-first", "validate-first")
        require(bool(args.request) == needs_request and bool(args.admission) == (args.action == "validate-first"),
                "Request is required for composition and admission only for validate-first")
        require(args.context_config is None or needs_request,
                "Context configuration is only used during composition/export")
        contexts = (ContextConfig(**read_json(args.context_config, args.max_bytes))
                    if args.context_config else ContextConfig())
        kg, templates, config, lexical, binding = _inputs(args)
        if args.action == "seal-population":
            document = read_json(args.population, args.max_bytes)
            reference_index(document, templates, binding["snapshot"], snapshot_identity=binding)
            seal(args.output, "population", document, binding, compressed=args.gzip, limit=args.max_bytes)
            return
        population, digest = unseal(args.population, "population", binding, args.max_bytes)
        refs = reference_index(population, templates, binding["snapshot"], snapshot_identity=binding)
        admission_binding = {**binding, "population_sha256": digest}
        if args.action == "qualify":
            document = generate(kg, list(refs.values()), templates, config, ControlledBackend(), lexical=lexical)
            admission_index(document, refs, config)
            seal(args.output, "admission", document, admission_binding, compressed=args.gzip, limit=args.max_bytes)
            return
        admission = None
        if args.admission:
            admission, _ = unseal(args.admission, "admission", admission_binding, args.max_bytes)
        request = read_json(args.request, args.max_bytes)
        result, ids, counts, linguistic, files = execute(
            kg, population, templates, refs, request, config, lexical, admission=admission, contexts=contexts)
        args.output.mkdir(mode=0o700)
        if files:
            directory = args.output / "dataset"
            directory.mkdir(mode=0o700)
            for name, data in files.items():
                _atomic(directory / name, data)
        if linguistic is not None:
            seal(args.output / "selected-admission", "selection-admission", linguistic,
                 {**admission_binding, "selection_sha256": fingerprint(result["selected_ids"])},
                 compressed=args.gzip, limit=args.max_bytes)
        selection = {k: v for k, v in result.items() if k != "selected"}
        _atomic(args.output / "result.json", json_bytes({
            "binding": admission_binding, "policy": args.action, "formal_count": len(refs),
            "composition": selection, "selection_sha256": fingerprint(result["selected_ids"]),
            "admission_counts": counts, "exported_ids": ids,
            "exported_reference_count": len(ids),
            "exported_record_count": len(ids) * (len(contexts.sizes) or 1),
            "export_deficit": result["request"]["target"] - len(ids)}))
    except IncompleteQualification as error:
        parser.exit(2, f"Incomplete qualification: {error}\n")
    except (ValueError, KeyError, TypeError, OSError, TimeoutError) as error:
        parser.exit(2, f"Resume failed: {error}\n")


if __name__ == "__main__":
    main()

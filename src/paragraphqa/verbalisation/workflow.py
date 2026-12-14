"""Shared Composer, CLI and review adapters for the 0.5.0 language stage."""
import json
from pathlib import Path

from rdflib import URIRef

from ..snapshot_identity import require_same
from ..templates.model import Template, portable_iri
from ..sampling.controlled_cli import export
from .backends import ControlledBackend, OllamaBackend
from .lexicon import Lexicon
from .lexical_resources import DictionaryEntry, LayeredLexicon, LexicalResource
from .pipeline import PipelineConfig, run_instance, summarize
from .review import human_metrics, review
from .semantic import label_cache


def template_index(documents):
    templates = {}
    for document in documents:
        for record in ([entry["template"] for entry in document["templates"]] if "templates" in document else [document]):
            template = Template.from_document(record)
            templates.setdefault(template.template_id, template)
    return templates


def references(document):
    entries = document["selected"] if isinstance(document, dict) else document
    rows = {}
    for entry in entries:
        row = entry.get("instance", entry)
        identity = row["instance_id"]
        if identity in rows and row != rows[identity]:
            raise ValueError("Conflicting reference records share an instance ID")
        rows.setdefault(identity, row)
    return rows


def backend_from_dict(options):
    fields = dict(options)
    kind = fields.pop("kind", "controlled")
    if kind == "controlled" and not fields:
        return ControlledBackend()
    if kind == "ollama":
        return OllamaBackend(**fields)
    raise ValueError("Unknown backend or unexpected backend options")


def vocabulary_for(graph, ontology=None, lexical=None):
    if lexical is None:
        return Lexicon(graph, ontology)
    if not isinstance(lexical, dict) or set(lexical) - {"dictionary", "label_properties", "description_properties"}:
        raise ValueError("Invalid lexical configuration")
    def properties(name):
        values = lexical.get(name, [])
        if not isinstance(values, list) or not all(map(portable_iri, values)):
            raise ValueError(f"{name} must be a list of absolute IRIs")
        return tuple(map(URIRef, values))

    dictionary = []
    entries = lexical.get("dictionary", [])
    required = {"term", "role", "text", "source"}
    if not isinstance(entries, list):
        raise ValueError("Lexical dictionary must be a JSON array")
    for row in entries:
        if (not isinstance(row, dict) or not required <= row.keys() <= required | {"language"}
                or not all(isinstance(row[k], str) for k in required)
                or not portable_iri(row["term"])
                or (row.get("language") is not None and not isinstance(row["language"], str))):
            raise ValueError("Invalid lexical dictionary entry")
        dictionary.append(DictionaryEntry(URIRef(row["term"]), row["role"], row["text"],
                                          row["source"], row.get("language")))
    label_properties = properties("label_properties")
    descriptions = properties("description_properties")
    resources = [LexicalResource("configured-snapshot", graph, label_properties=label_properties,
                                 description_properties=descriptions)]
    if ontology is not None:
        resources.append(LexicalResource("ontology", ontology))
    return LayeredLexicon(graph, resources=resources, dictionary=dictionary)


def generate(kg, source, templates, config=None, backend=None, *, measure=False, ontology=None, lexical=None):
    rows = references(source)
    config = config or PipelineConfig()
    backend = backend or ControlledBackend()
    vocabulary = vocabulary_for(kg.graph, ontology, lexical)
    context = label_cache(vocabulary)
    reports = []
    for identity, reference in sorted(rows.items()):
        require_same(reference, kg.metadata)
        if reference["graph_fingerprint"] != kg.metadata["graph_sha256"]:
            raise ValueError("Reference belongs to a different snapshot")
        template = templates[reference["template_id"]]
        reports.append(run_instance(template, reference, vocabulary, backend, config, context=context, measure=measure))
    return {"schema_version": "0.5.0", "reports": reports, "distribution": summarize(reports),
            "human": human_metrics(reports)}


def apply_review(document, action, refs, templates, vocabulary):
    identity = action["instance_id"]
    reports = []
    changed = False
    for report in document["reports"]:
        if report["lineage"]["instance_id"] == identity:
            reference = refs[identity]
            template = templates[reference["template_id"]]
            report = review(report, action, template, reference, vocabulary)
            changed = True
        reports.append(report)
    if not changed:
        raise ValueError("Unknown review instance")
    return {**document, "reports": reports, "distribution": summarize(reports), "human": human_metrics(reports)}


def cli_run(args):
    from ..ingestion import load_kg
    from rdflib import Graph

    paths = [args.kg, args.instances, *args.template]
    ontology = None
    if args.ontology:
        paths.append(args.ontology)
        ontology = (Graph().parse(args.ontology, format="xml")
                    if args.ontology.suffix.lower() in (".rdf", ".owl", ".xml")
                    else load_kg(args.ontology).graph)
    kg = load_kg(args.kg, canonicalization=getattr(args, "canonicalization", "legacy"))
    templates = template_index(json.loads(p.read_bytes()) for p in args.template)
    source = json.loads(args.instances.read_bytes())
    if args.command == "review-questions":
        paths.extend([args.report, args.action])
        action = json.loads(args.action.read_bytes())
        refs = references(source)
        require_same(refs[action["instance_id"]], kg.metadata)
        if refs[action["instance_id"]]["graph_fingerprint"] != kg.metadata["graph_sha256"]:
            raise ValueError("Review reference belongs to a different snapshot")
        result = apply_review(json.loads(args.report.read_bytes()), action, refs, templates, Lexicon(kg.graph, ontology))
    else:
        paths.append(args.config)
        job = json.loads(args.config.read_bytes())
        if set(job) - {"pipeline", "backend", "lexical"}:
            raise ValueError("Unrecognized question workflow configuration")
        options = dict(job.get("pipeline", {}))
        if "formulations" not in options and isinstance(source, dict):
            request = source.get("request", {})
            if "formulations_per_instance" in request:
                options["formulations"] = request["formulations_per_instance"]
        lexical = job.get("lexical")
        if isinstance(lexical, dict) and isinstance(lexical.get("dictionary"), str):
            path = args.config.parent / Path(lexical["dictionary"])
            paths.append(path)
            lexical = lexical | {"dictionary": json.loads(path.read_bytes())}
        result = generate(kg, source, templates, PipelineConfig(**options),
                          backend_from_dict(job.get("backend", {})), measure=args.measure,
                          ontology=ontology, lexical=lexical)
    export(args.output, result, paths)

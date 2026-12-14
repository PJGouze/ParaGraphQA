"""File adapter for answer-blind verbalisation."""

import json

from rdflib import Graph

from ..ingestion import load_kg
from ..templates.model import Template
from . import Grounding, Lexicon, verbalise


def lexical_inputs(graph_path, ontology_path):
    kg = load_kg(graph_path)
    ontology = None
    if ontology_path:
        if ontology_path.suffix.lower() in (".rdf", ".owl", ".xml"):
            ontology = Graph().parse(ontology_path, format="xml")
        else:
            ontology = load_kg(ontology_path).graph
    return kg.metadata["graph_sha256"], Lexicon(kg.graph, ontology)


def run(graph, ontology, source, template_paths, output):
    paths = [graph, source, *template_paths] + ([ontology] if ontology else [])
    if output.resolve() in {path.resolve() for path in paths}:
        raise ValueError("Use a separate verbalisation output path")
    fingerprint, lexicon = lexical_inputs(graph, ontology)
    templates = {}
    for path in template_paths:
        template = Template.from_document(json.loads(path.read_bytes()))
        templates[template.template_id] = template
    rows = []
    for line in source.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        grounding = Grounding.from_instance(json.loads(line))
        if grounding.graph_fingerprint != fingerprint:
            raise ValueError("Instance fingerprint differs from the supplied graph")
        rows.append(verbalise(grounding, lexicon, template=templates.get(grounding.template_id)))
    output.write_text("".join(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n" for row in rows),
                      encoding="utf-8")

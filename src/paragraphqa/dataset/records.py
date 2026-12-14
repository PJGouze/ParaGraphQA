"""Versioned scientific records and an allowlisted evaluation projection."""
from copy import deepcopy
from re import fullmatch

from rdflib import Variable

from ..snapshot_identity import FIELD, fields, identity, require_same
from ..patterns.model import decode_term
from ..sampling.capacity_composer import fingerprint
from ..sampling.capacity_profiles import template_features, verified
from ..templates.compilation import UnsupportedCompilation, compile_template
from ..templates.instance_model import instance_id
from ..verbalisation.pipeline import _variant_id
from .contexts import Exploration, decode_rows

VERSION = "1.0.0"


def build_records(kg, items, config=None, budget=None):
    """Build records from (Template, verified reference, linguistic report) triples."""
    explorer = Exploration(kg, config, budget)
    snapshot = kg.metadata["graph_sha256"]
    records, archive = [], {"rejected": [], "incomplete": [], "undetermined": []}
    seen = set()
    for template, reference, report in items:
        digest = fingerprint(reference)
        ident = reference["instance_id"]
        if ident in seen:
            raise ValueError(f"Duplicate formal instance {ident}")
        seen.add(ident)
        if not verified(reference):
            archive["incomplete"].append({"reference": deepcopy(reference), "reason": "unverified_reference"})
            continue
        require_same(reference, kg.metadata)
        if reference["graph_fingerprint"] != snapshot or reference["template_id"] != template.template_id:
            raise ValueError(f"Snapshot or template mismatch for {ident}")
        features = template_features(template)
        lineage = report["lineage"]
        require_same(lineage, reference)
        if any(lineage.get(k) != v for k, v in (features | {
            "instance_id": ident, "snapshot": snapshot, "reference_sha256": digest,
        }).items()):
            raise ValueError(f"Verbalisation lineage mismatch for {ident}")
        params = {Variable(k): decode_term(v) for k, v in reference["parameters"].items()}
        if reference["answer_variables"] != list(map(str, template.answer_variables)):
            raise ValueError(f"Answer-column mismatch for {ident}")
        if ident != instance_id(template, params, snapshot):
            raise ValueError(f"Formal identity mismatch for {ident}")
        accepted = []
        for candidate in report["candidates"]:
            original = candidate.get("automatic")
            validation = candidate.get("validation", {})
            if (candidate.get("status") == original == validation.get("decision") == "accept"
                    and validation.get("textual_entailment", {}).get("status") == "accept"
                    and validation.get("semantic_parse", {}).get("status") in
                    ("canonical_identity", "demonstrated_equivalence")
                    and validation.get("reference_checks") == []
                    and candidate["id"] == _variant_id(reference, candidate["text"])):
                accepted.append(candidate)
            else:
                disposition = "rejected" if candidate.get("status") == "reject" else "undetermined"
                archive[disposition].append({"lineage": deepcopy(lineage), "candidate": deepcopy(candidate)})
        if not accepted:
            if not report["candidates"]:
                archive["undetermined"].append({"lineage": deepcopy(lineage), "reason": "no_candidate",
                                                "attempts": deepcopy(report.get("attempts", []))})
            continue
        contexts = explorer.build(template, reference)
        try:
            sparql = {"query": compile_template(template, params).answer_query, "portable": True}
        except UnsupportedCompilation as error:
            sparql = {"query": None, "portable": False, "reason": str(error)}
        common = {
            **fields(kg.metadata),
            "schema_version": VERSION, "snapshot": snapshot,
            "Eq": reference["parameters"], "Ea": reference["answers"], "Ga": reference["answer_graph"]["triples"],
            "metadata": {
                **features, "template_id": template.template_id, "instance_id": ident,
                "reference_sha256": digest, "template": template.to_document(),
                "answer_columns": reference["answer_variables"], "sparql": sparql,
                "answerability": reference["answerability"], "completeness": reference["completeness"],
                "perturbation": reference.get("perturbation"),
                "related_parents": sorted(set(report.get("related_parents", ()))),
                "aliases": {"version": "14e-aliases-v1", "entries": report["lexical_context"]},
            },
        }
        for candidate in accepted:
            for index, context in enumerate(contexts or [None]):
                row = deepcopy(common)
                row["q"] = candidate["text"]
                row["id"] = "d-" + fingerprint([snapshot, candidate["id"],
                                                 context["triples"] if context else None, index])[:24]
                row["metadata"].update(formulation_id=candidate["id"], context_index=index if context else None,
                                       linguistic={"status": "automatically_accepted", "human_validated": False,
                                                   "checks": deepcopy(candidate["validation"])})
                if context is not None:
                    row["Gq"] = deepcopy(context["triples"])
                    row["metadata"]["context"] = deepcopy({k: v for k, v in context.items() if k != "triples"})
                records.append(row)
    validate_records(records)
    return records, archive


def _term(term):
    if (not isinstance(term, dict) or term.get("kind") not in ("iri", "literal", "bnode")
            or not isinstance(term.get("value"), str)):
        raise ValueError("Invalid RDF term")
    keys = set(term) - {"kind", "value"}
    if (keys - ({"datatype", "language"} if term["kind"] == "literal" else set()) or len(keys) > 1
            or any(not isinstance(term[k], str) or not term[k] for k in keys)
            or term["kind"] != "literal" and not term["value"]):
        raise ValueError("Invalid RDF term qualifiers")
    decode_term(term)


def _rows(rows, arity, graph=False):
    if not isinstance(rows, list):
        raise ValueError("Expected RDF rows")
    for row in rows:
        if not isinstance(row, list) or len(row) != arity:
            raise ValueError("RDF row arity mismatch")
        for term in row:
            _term(term)
        if graph and (row[0]["kind"] == "literal" or row[1]["kind"] != "iri"):
            raise ValueError("Invalid RDF triple")
    decoded = decode_rows(rows)
    if len(decoded) != len(rows):
        raise ValueError("Duplicate RDF row")
    return decoded


def validate_records(records, *, evaluation=False):
    core = {"schema_version", "id", "q", "Eq", "snapshot"}
    required = core if evaluation else core | {"Ea", "Ga", "metadata"}
    seen = set()
    snapshots = {}
    for row in records:
        if not isinstance(row, dict) or not required <= row.keys() or row.keys() - (required | {"Gq", FIELD}):
            raise ValueError("Invalid dataset fields")
        if (row["schema_version"] != VERSION or not isinstance(row["q"], str) or not row["q"].strip()
                or not isinstance(row["id"], str) or not row["id"] or row["id"] in seen
                or not isinstance(row["snapshot"], str) or not fullmatch(r"[a-f0-9]{64}", row["snapshot"])):
            raise ValueError("Invalid record identity, text or snapshot")
        seen.add(row["id"])
        mode = identity(row)
        if snapshots.setdefault(row["snapshot"], mode) != mode:
            raise ValueError("Incompatible snapshot canonicalization identities")
        if not isinstance(row["Eq"], dict) or any(not isinstance(key, str) or not key for key in row["Eq"]):
            raise ValueError("Expected role-labelled RDF parameters")
        for term in row["Eq"].values():
            _term(term)
        context = _rows(row["Gq"], 3, graph=True) if "Gq" in row else None
        if evaluation:
            continue
        meta = row["metadata"]
        fields = {"template_id", "instance_id", "formulation_id", "semantic_pattern_id", "family_id",
                  "directed_topology_id", "undirected_topology_id", "reference_sha256",
                  "aliases", "sparql", "linguistic", "completeness", "perturbation", "context_index", "template"}
        if not isinstance(meta, dict) or not fields | {"answer_columns", "answerability"} <= meta.keys():
            raise ValueError("Missing supervision metadata")
        columns = meta["answer_columns"]
        if not columns or len(columns) != len(set(columns)) or set(columns) & row["Eq"].keys():
            raise ValueError("Invalid answer columns")
        answers = _rows(row["Ea"], len(columns))
        evidence = _rows(row["Ga"], 3, graph=True)
        status = "positive" if answers and evidence else "verified_negative" if not answers and not evidence else None
        if not status or meta["answerability"] != status or any(
            meta["completeness"].get(key) != "exact" for key in ("search", "answers", "answer_graph")
        ):
            raise ValueError("Dataset requires a complete positive or verified negative")
        if context is not None:
            if not evidence <= context:
                raise ValueError("Context must include all evidence")
            provenance = meta.get("context", {}).get("provenance")
            if provenance is not None:
                tagged = _rows([entry["triple"] for entry in provenance], 3, graph=True)
                if tagged != context - evidence:
                    raise ValueError("Distractor provenance does not match the context")
        if meta["linguistic"]["status"] != "automatically_accepted" or meta["linguistic"]["human_validated"] is not False:
            raise ValueError("Expected automatically accepted language only")
    return records


def evaluation_inputs(records):
    """Project only identifiers, question inputs and unannotated context triples."""
    validate_records(records)
    return [{key: deepcopy(row[key]) for key in ("schema_version", "id", "snapshot", "q", "Eq", "Gq", FIELD) if key in row}
            for row in records]

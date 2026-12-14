from importlib.resources import files
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from rdflib import BNode, Graph, Literal, Namespace, RDF, Variable
from rdflib.namespace import XSD

from paragraphqa import (Catalogue, ExtractionConfig, Guard, Pattern, ValidationBudget, export_dot,
                            extract_patterns, graph_view, load_kg, proof_view, recompute_support, reconstruct_proofs,
                            validate_witness, verify_sparql)
from paragraphqa.catalogue import pattern_from_view
from paragraphqa.patterns.model import classify
from paragraphqa.semantic_profiles import shexer_shacl_profile

EX = Namespace("urn:integration:")
X, Y, Z = map(Variable, "xyz")


def make_graph():
    graph = Graph()
    for triple in [(EX.a, EX.p, EX.b), (EX.b, EX.q, EX.c), (EX.a, EX.r, EX.c),
                   (EX.a, RDF.type, EX.Start), (EX.c, RDF.type, EX.Result)]:
        graph.add(triple)
    return graph


class Package(unittest.TestCase):
    def test_local_turtle_nt_and_lexical_form(self):
        line = '<urn:a> <urn:b> "001"^^<http://www.w3.org/2001/XMLSchema#integer> .\n'
        with tempfile.TemporaryDirectory() as directory:
            for filename in ("arbitrary.ttl", "arbitrary.nt"):
                path = Path(directory) / filename
                path.write_text(line)
                kg = load_kg(path)
                self.assertEqual(str(next(kg.graph.objects())), "001")
                self.assertEqual(next(kg.graph.objects()).datatype, XSD.integer)
                self.assertIsNotNone(kg.metadata["file_sha256"])

    def test_graph_fingerprint_and_ontology_remain_separate(self):
        graph = make_graph()
        ontology = Graph().add((EX.a, RDF.type, EX.Other))
        loaded = load_kg(graph, ontology=ontology)
        self.assertEqual(loaded.metadata["triples"], 5)
        self.assertEqual(loaded.ontology.metadata["role"], "ontology")
        self.assertNotIn((EX.a, RDF.type, EX.Other), loaded.graph)
        self.assertEqual(load_kg(graph).metadata["graph_sha256"], loaded.metadata["graph_sha256"])

    def test_fingerprints_blank_renaming(self):
        g, h = Graph(), Graph()
        for graph, name in ((g, "a"), (h, "other")):
            graph.add((EX.a, EX.p, BNode(name)))
            graph.add((BNode(name), EX.q, Literal("ref", lang="fr")))
        self.assertEqual(load_kg(g).metadata["graph_sha256"], load_kg(h).metadata["graph_sha256"])

    def test_configuration_rejects_invalid_and_loads_profiles(self):
        self.assertFalse(ExtractionConfig.profile("09b").composition)
        self.assertIsNone(ExtractionConfig().discovery_seconds)
        self.assertEqual(ExtractionConfig.from_dict({"validation": {"states": 4}}).validation.states, 4)
        with self.assertRaises(ValueError):
            ExtractionConfig(max_variables=9)
        with self.assertRaises(ValueError):
            ValidationBudget(seconds=float("inf"))

    def test_canonical_identifiers_and_symmetry(self):
        original = Pattern(((X, EX.p, Y), (X, EX.p, Z)), root=Y)
        renamed = Pattern(((Z, EX.p, Y), (Z, EX.p, X)), root=X)
        self.assertEqual(original.ids(), renamed.ids())
        root_changed = Pattern(original.triples, root=X)
        self.assertNotEqual(original.ids()["rooted_pattern_id"], root_changed.ids()["rooted_pattern_id"])
        changed = Pattern(((X, EX.q, Y), (X, EX.p, Z)), root=Y)
        self.assertEqual(original.ids()["topology_id"], changed.ids()["topology_id"])
        self.assertNotEqual(original.ids()["structural_pattern_id"], changed.ids()["structural_pattern_id"])
        alias = Pattern(((X, EX.p, Y), (Y, EX.p, X)))
        self.assertNotEqual(alias.ids()["topology_id"], original.ids()["topology_id"])

    def test_explicit_constraints_and_observations(self):
        core = ((X, EX.r, Y),)
        base = Pattern(core)
        typed = Pattern(core, ((X, RDF.type, EX.Start),), (Guard(Y, "iri"),))
        self.assertEqual(base.ids()["structural_pattern_id"], typed.ids()["structural_pattern_id"])
        self.assertNotEqual(base.ids()["semantic_pattern_id"], typed.ids()["semantic_pattern_id"])
        self.assertEqual(pattern_from_view(graph_view(typed)).ids(), typed.ids())
        cat = extract_patterns(load_kg(make_graph()))
        discovered = cat.inspect(base.ids()["structural_pattern_id"])
        self.assertTrue(any(profile["observed_types"] for profile in discovered["observed_profiles"].values()))
        self.assertEqual(discovered["effective_constraints"], {"types": [], "guards": []})

    def test_union_keeps_provenance_and_possible_roots(self):
        kg = load_kg(make_graph())
        cat = extract_patterns(kg)
        direct = cat.inspect(Pattern(((X, EX.p, Y),)).ids()["structural_pattern_id"])
        self.assertEqual({p["method"] for p in direct["provenance"]}, {"characteristic_sets", "composition"})
        self.assertEqual(len(direct["possible_roots"]), 2)
        self.assertEqual(recompute_support(kg, cat.pattern(direct["possible_roots"][0]["id"]))["distinct_centers"], 1)
        triangle = Pattern(((X, EX.p, Y), (Y, EX.q, Z), (X, EX.r, Z)))
        self.assertEqual(cat.inspect(triangle.ids()["structural_pattern_id"])["topology"]["family"], "triangle")
        without = extract_patterns(kg, ExtractionConfig(composition=False))
        with self.assertRaises(KeyError):
            without.inspect(triangle.ids()["structural_pattern_id"])

    def test_concrete_evidence_graph_has_separate_nodes(self):
        node = BNode("source")
        view = proof_view([(node, EX.p, Literal("texte", lang="fr")), (node, RDF.type, EX.Start)])
        self.assertTrue(any(n["term"]["kind"] == "bnode" for n in view["nodes"]))
        self.assertTrue(any(n["term"].get("language") == "fr" for n in view["nodes"]))
        self.assertEqual({e["kind"] for e in view["edges"]}, {"type", "relation"})
        with self.assertRaises(ValueError):
            proof_view([(X, EX.p, EX.a)])

    def test_classification_parallel_loop_tree_and_chain(self):
        self.assertIn("parallel", classify(((X, EX.p, Y), (X, EX.q, Y)))["tags"])
        self.assertEqual(classify(((X, EX.p, X),))["family"], "loop")
        self.assertEqual(classify(((X, EX.p, Y), (Y, EX.q, Z)))["family"], "chain")
        v, w = map(Variable, "vw")
        tree = ((X, EX.p, Y), (X, EX.q, Z), (Y, EX.q, v), (Y, EX.r, w))
        self.assertEqual(classify(tree)["family"], "tree")

    def test_witness_support_and_progressive_status(self):
        kg = load_kg(make_graph())
        pattern = Pattern(((X, EX.p, Y), (Y, EX.q, Z)))
        self.assertEqual(validate_witness(kg, pattern, {X: EX.a, Y: EX.b, Z: EX.c})["status"], "verified")
        self.assertEqual(validate_witness(kg, pattern, {X: EX.a, Y: EX.c, Z: EX.b})["status"], "invalid")
        unknown = recompute_support(kg, pattern, ValidationBudget(states=1))
        self.assertEqual(unknown["status"], "unknown")
        self.assertIsNone(unknown["distinct_bindings"])
        self.assertTrue(unknown["budget_exceeded"])
        exact = recompute_support(kg, pattern)
        self.assertEqual(exact["distinct_bindings"], 1)
        self.assertEqual(exact["injective_mni"], 1)
        absent = Pattern(((X, EX.missing, Y),))
        self.assertEqual(recompute_support(kg, absent)["distinct_bindings"], 0)

    def test_lower_bound_not_a_truncated_total(self):
        graph = Graph()
        graph.add((EX.a, EX.p, EX.b))
        graph.add((EX.a, EX.p, EX.c))
        result = recompute_support(load_kg(graph), Pattern(((X, EX.p, Y),)), ValidationBudget(bindings=1))
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["bindings_lower_bound"], 1)
        self.assertIsNone(result["distinct_bindings"])
        self.assertIsNone(result["distinct_proofs"])

    def test_stability_across_processes(self):
        import os
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "blank.ttl"
            source.write_text("@prefix ex: <urn:ex:>. [] ex:p ex:a; ex:q ex:b. ex:a ex:r ex:b.")
            produced = []
            for seed in ("7", "123"):
                out = Path(directory) / f"{seed}.json.gz"
                subprocess.run([sys.executable, "-m", "paragraphqa.cli", "extract",
                                "--kg", str(source), "--output", str(out)], check=True, capture_output=True,
                               env={**os.environ, "PYTHONHASHSEED": seed})
                produced.append(out.read_bytes())
            self.assertEqual(*produced)

    def test_guards_and_independent_sparql(self):
        graph = Graph()
        graph.add((EX.a, EX.label, Literal("m", lang="fr")))
        graph.add((EX.a, EX.label, Literal("m")))
        kg = load_kg(graph)
        motif = Pattern(((X, EX.label, Y),), guards=(Guard(Y, "language", "FR"),))
        self.assertEqual(recompute_support(kg, motif)["distinct_bindings"], 1)
        self.assertEqual(verify_sparql(kg, motif), {"status": "verified", "binding_count": 1})
        self.assertEqual(len(reconstruct_proofs(kg, motif)["solutions"]), 1)

    def test_ground_pattern_uses_empty_binding(self):
        kg = load_kg(make_graph())
        pattern = Pattern(((EX.a, EX.p, EX.b),))
        self.assertEqual(reconstruct_proofs(kg, pattern)["solutions"], [({}, pattern.triples)])
        self.assertEqual(verify_sparql(kg, pattern), {"status": "verified", "binding_count": 1})
        self.assertIsNone(recompute_support(kg, pattern)["injective_mni"])

    def test_operation_budget_and_determinism(self):
        graph = make_graph()
        other = Graph()
        for triple in reversed(sorted(graph)):
            other.add(triple)
        config = ExtractionConfig(discovery_operations=2)
        a, b = (extract_patterns(load_kg(g), config).document for g in (graph, other))
        self.assertEqual(a, b)
        self.assertEqual(a["limits"]["truncation"]["composition"]["coupes"]["operation_limit"], 1)

    def test_serialization_dot_and_schema(self):
        catalogue = extract_patterns(load_kg(make_graph()))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "out.json.gz"
            catalogue.export(path)
            self.assertEqual(catalogue.document, Catalogue.load(path).document)
            schema = json.loads(files("paragraphqa.catalogue").joinpath("schema.json").read_text())
            self.assertEqual(schema["properties"]["schema_version"]["const"], catalogue.document["schema_version"])
            graph_file = Path(directory) / "graph.dot"
            export_dot(catalogue.document["patterns"][0]["graph"], graph_file)
            self.assertIn("->", graph_file.read_text())

    @unittest.skipUnless(importlib.util.find_spec("jsonschema"), "optional schema validator")
    def test_json_schema_validate_and_reject(self):
        from jsonschema import Draft202012Validator, ValidationError
        schema = json.loads(files("paragraphqa.catalogue").joinpath("schema.json").read_text())
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema)
        data = extract_patterns(load_kg(make_graph())).document
        validator.validate(data)
        del data["patterns"][0]["graph"]["edges"][0]["target"]
        with self.assertRaises(ValidationError):
            validator.validate(data)

    def test_cli_and_optional_shexer_adapter(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "source.unknown"
            path.write_text('<urn:a> <urn:p> <urn:b> .')
            shape = root / "schema.ttl"
            shape.write_text('@prefix sh: <http://www.w3.org/ns/shacl#>. <urn:s> a sh:NodeShape.')
            self.assertEqual(shexer_shacl_profile(shape)["method"], "shexer-export")
            output = root / "selected.json"
            subprocess.run([sys.executable, "-m", "paragraphqa.cli", "extract", "--kg", str(path), "--format",
                            "nt", "--shexer-shacl", str(shape), "--output", str(output)],
                           check=True, capture_output=True)
            catalogue = json.loads(output.read_text())
            identifier = catalogue["patterns"][0]["identifiers"]["structural_pattern_id"]
            args = [sys.executable, "-m", "paragraphqa.cli", "validate", "--kg", str(path), "--format", "nt",
                    "--catalogue", str(output), "--pattern", identifier]
            result = subprocess.run(args, check=True, capture_output=True, text=True)
            self.assertEqual(json.loads(result.stdout)["distinct_bindings"], 1)
            inspection = subprocess.run([sys.executable, "-m", "paragraphqa.cli", "inspect", "--catalogue",
                                         str(output), "--pattern", identifier], check=True, capture_output=True, text=True)
            self.assertEqual(json.loads(inspection.stdout)["identifiers"]["structural_pattern_id"], identifier)
            self.assertNotIn("shexer", sys.modules)
            self.assertNotIn("grami", sys.modules)


if __name__ == "__main__":
    unittest.main()

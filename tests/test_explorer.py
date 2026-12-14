import importlib.util
import json
from pathlib import Path
import tempfile
import time
import unittest

from rdflib import BNode, Graph, Literal, Namespace, Variable

from paragraphqa import ExtractionConfig, Pattern, extract_patterns, graph_view, load_kg, proof_view
from paragraphqa.explorer.catalogue_view import (
    Filters, directed_cycle, filter_patterns, index_catalogue, matches_kg, overview, paginate, public_metadata, read_catalogue,
)
from paragraphqa.explorer.graph_view import elements, interactive_html, thumbnail
from paragraphqa.explorer.selection import graph_transition, selection_export
from paragraphqa.explorer.worker import Job

EX = Namespace("urn:explorer:")
X, Y = map(Variable, "xy")
OPTIONAL = importlib.util.find_spec("streamlit") is not None and importlib.util.find_spec("jsonschema") is not None


def fixture():
    return load_kg(Graph().add((EX.s, EX.p, EX.o)).add((EX.s, EX.label, Literal("bonjour", lang="fr"))))


class Explorer(unittest.TestCase):
    def test_match_and_portable_metadata(self):
        kg = fixture()
        catalogue = extract_patterns(kg)
        self.assertTrue(matches_kg(catalogue, kg))
        self.assertFalse(matches_kg(catalogue, load_kg(Graph())))
        self.assertNotIn("source", public_metadata(catalogue)["kg"])
        self.assertNotIn("parse_warnings", public_metadata(catalogue)["kg"])
        self.assertTrue(overview(kg)["namespaces"])
        self.assertNotIn("http://xmlns.com/foaf/0.1/", overview(kg)["namespaces"])

    @unittest.skipUnless(OPTIONAL, "Explorer group is optional")
    def test_schema_load_and_dangling_reference(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalogue.json.gz"
            catalogue = extract_patterns(fixture())
            catalogue.export(path)
            self.assertEqual(catalogue.document, read_catalogue(path.read_bytes()).document)
            bad = catalogue.document
            bad["patterns"][0]["graph"]["edges"][0]["target"] = "missing"
            with self.assertRaisesRegex(ValueError, "Dangling"):
                read_catalogue(json.dumps(bad).encode())
            del bad["patterns"][0]["graph"]["edges"][0]["target"]
            with self.assertRaisesRegex(ValueError, "schema"):
                read_catalogue(json.dumps(bad).encode())

    def test_filters_support_none_versus_zero_and_pagination(self):
        catalogue = extract_patterns(fixture())
        facts = index_catalogue(catalogue)
        self.assertEqual(len(filter_patterns(facts, Filters(support_availability="unknown"))), len(facts))
        self.assertEqual(filter_patterns(facts, Filters(min_support=0)), [])
        self.assertTrue(filter_patterns(facts, Filters(min_support=1, support_basis="root_centers")))
        measured = {facts[0]["identifier"]: {"status": "exact", "distinct_bindings": 0}}
        self.assertEqual(filter_patterns(facts, Filters(min_support=0, status="exact"), measured), facts[:1])
        self.assertTrue(filter_patterns(facts, Filters(predicate=str(EX.label), literals=True)))
        self.assertEqual(paginate(facts, 500, 2)[1:], (2, 2))

    def test_selection_transitions_every_visible_filter(self):
        selection = {"p2", "p1"}
        state = {"selection": selection, "active_hash": "old", "catalogue": object(), "measures": {"p1": 2}}
        self.assertEqual(selection_export("old", selection)["pattern_ids"], ["p1", "p2"])
        graph_transition(state, "old")
        self.assertEqual(state["selection"], selection)
        graph_transition(state, "new")
        self.assertNotIn("catalogue", state)
        self.assertNotIn("measures", state)
        self.assertFalse(state["selection"])

    def test_orientation_parallel_loop_and_shared_node(self):
        pattern = Pattern(((X, EX.p, Y), (X, EX.q, Y), (Y, EX.loop, Y)))
        view = graph_view(pattern)
        data = elements(view)
        self.assertEqual(len(data), 5)
        self.assertEqual([(edge["source"], edge["target"]) for edge in view["edges"]].count(
            ("variable:x", "variable:y")), 2)
        self.assertTrue(directed_cycle(view))
        self.assertFalse(directed_cycle(graph_view(Pattern(((X, EX.p, Y), (X, EX.q, Y))))))
        proof = proof_view([(BNode("a"), EX.p, Literal("Français", lang="fr"))])
        self.assertTrue(any(e["data"].get("detail", {}).get("language") == "fr" for e in elements(proof)))

    @unittest.skipUnless(OPTIONAL, "Explorer group is optional")
    def test_graph_assets_local_and_payload_escaped(self):
        graph = proof_view([(EX.a, EX.label, Literal("</script><script>unexpected()</script>"))])
        html = interactive_html(graph)
        self.assertNotIn("<script>unexpected()</script>", html)
        self.assertIn("\\u003c/script", html)
        self.assertIn("connect-src 'none'", html)
        self.assertTrue(thumbnail(graph).startswith(b"\x89PNG"))

    def test_activated_methods(self):
        kg = fixture()
        catalogue = extract_patterns(kg, ExtractionConfig(characteristic_sets=False))
        self.assertTrue(catalogue.document["patterns"])
        self.assertTrue(all(p["method"] == "composition" for e in catalogue.document["patterns"] for p in e["provenance"]))
        with self.assertRaises(ValueError):
            ExtractionConfig(characteristic_sets=False, composition=False)

    def test_worker_support_and_cancel(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "source.nt"
            path.write_text("<urn:s> <urn:p> <urn:o> .")
            kg = load_kg(path)
            # Same predicate as the local graph, independent of the framework.
            from rdflib import URIRef
            request = {"source": str(path), "action": "support", "graph_sha256": kg.metadata["graph_sha256"],
                       "graph": graph_view(Pattern(((X, URIRef("urn:p"), Y),))),
                       "budget": {"states": 20, "bindings": 2}}
            job = Job(request, 10)
            self.addCleanup(job.stop)
            for _ in range(100):
                state, result = job.poll()
                if state != "running":
                    break
                time.sleep(.02)
            self.assertEqual(state, "done")
            self.assertEqual(result["distinct_bindings"], 1)
            cancelled = Job(request, 10)
            cancelled.stop()
            self.assertIsNotNone(cancelled.process.poll())

    def test_worker_deadline_applies_without_polling(self):
        job = Job({"action": "support"}, .001)
        self.addCleanup(job.stop)
        time.sleep(.05)
        self.assertEqual(job.poll(), ("timeout", None))

    @unittest.skipUnless(OPTIONAL, "Explorer group is optional")
    def test_framework_smoke(self):
        from streamlit.testing.v1 import AppTest
        from paragraphqa import explorer

        at = AppTest.from_file(str(Path(explorer.__file__).with_name("app.py")), default_timeout=30).run()
        self.assertFalse(at.exception)
        self.assertEqual(at.title[0].value, "Knowledge Graph Overview")
        catalogue = extract_patterns(fixture())
        at.session_state["catalogue"] = catalogue
        at.session_state["index"] = index_catalogue(catalogue)
        at.radio(key="view").set_value("Semantic Pattern Catalogue").run()
        self.assertFalse(at.exception)
        next(b for b in at.button if b.label == "Select").click().run()
        at.radio(key="view").set_value("Dataset Composer").run()
        self.assertFalse(at.exception)
        self.assertEqual(at.metric[0].value, "1")


if __name__ == "__main__":
    unittest.main()

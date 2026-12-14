"""Regression cases for grammar-aware disclosure checks, without an RDF oracle."""
import unittest

from rdflib import Graph, Literal, RDF, URIRef, Variable
from rdflib.namespace import XSD

from paragraphqa.patterns.model import Pattern, rdf_term
from paragraphqa.templates import Template
from paragraphqa.verbalisation.controlled_language import render
from paragraphqa.verbalisation.pipeline import PipelineConfig, _reference_checks, run_instance, validate
from paragraphqa.verbalisation.semantic import ParseIssue, construct_frame, contract_of, label_cache, literal_surface
from paragraphqa.verbalisation.workflow import vocabulary_for


class DisclosureTest(unittest.TestCase):
    def fixture(self, predicate_label="relates to", class_label="expected kind"):
        p, cls, s, o = map(URIRef, ("urn:test:predicate", "urn:test:class", "urn:test:s", "urn:test:o"))
        graph = Graph()
        graph.add((s, p, o))
        graph.add((s, RDF.type, cls))
        x, y = Variable("x"), Variable("y")
        template = Template(Pattern(((x, p, y),), ((x, RDF.type, cls),)), (x, y),
                            type_provenance=("synthetic class",))
        dictionary = [{"term": str(t), "role": role, "text": label, "source": "synthetic"}
                      for t, role, label in ((p, "predicate", predicate_label), (cls, "class", class_label))]
        lexicon = vocabulary_for(graph, lexical={"dictionary": dictionary})
        frame, lexical = construct_frame(template, {}, lexicon)
        return template, frame, lexical, lexicon

    def verdict(self, term, *, predicate_label="relates to", class_label="expected kind",
                transform=lambda text: text, unresolved=False):
        template, frame, lexical, lexicon = self.fixture(predicate_label, class_label)
        reference = {"answers": [[rdf_term(Literal("unrelated synthetic value")), rdf_term(term)]]}
        context = label_cache(lexicon)
        if unresolved:
            class Unresolved:
                def resolve(self, text, role):
                    raise ParseIssue("ambiguous_entity")
            context = Unresolved()
        return validate(transform(render(frame, lexical)), frame, lexical, contract_of(template, {}),
                        context, reference, lexicon)

    def test_fixed_projection_separator_and_variable_positions(self):
        for text in ("and", "item A", "has"):
            with self.subTest(text=text):
                result = self.verdict(Literal(text))
                self.assertEqual(result["semantic_parse"]["status"], "canonical_identity")
                self.assertEqual(result["decision"], "accept")
                self.assertEqual(result["reference_checks"], [])

    def test_same_surface_in_lexical_and_grammatical_positions(self):
        for term, field in (("and", {"predicate_label": "opaque and label"}),
                            ("item A", {"class_label": "class item A label"}),
                            ("has", {"predicate_label": "predicate has label"})):
            with self.subTest(term=term):
                result = self.verdict(Literal(term), **field)
                self.assertEqual(result["semantic_parse"]["status"], "canonical_identity")
                self.assertEqual(result["reference_checks"], ["answer_disclosure"])
                self.assertEqual(result["decision"], "reject")

    def test_genuine_iri_and_literal_disclosure_in_free_text(self):
        for term, surface in ((Literal("cobalt"), "cobalt"), (URIRef("urn:test:answer"), "<urn:test:answer>"),
                              (Literal("and"), "and")):
            with self.subTest(term=term):
                result = self.verdict(term, transform=lambda text: text + f" The answer is {surface}.")
                self.assertEqual(result["semantic_parse"]["status"], "undetermined")
                self.assertIn("answer_disclosure", result["reference_checks"])
                self.assertEqual(result["decision"], "reject")

    def test_malformed_or_ambiguous_never_exempts_grammar(self):
        malformed = self.verdict(Literal("and"), transform=lambda text: text[:-1])
        ambiguous = self.verdict(Literal("and"), unresolved=True)
        for result in (malformed, ambiguous):
            self.assertEqual(result["semantic_parse"]["status"], "undetermined")
            self.assertIn("answer_disclosure", result["reference_checks"])
            self.assertEqual(result["decision"], "reject")

    def test_escaped_literal_and_short_typed_number_stay_detectable(self):
        literal = Literal('a"b')
        number = Literal("042", datatype=XSD.integer, normalize=False)
        for term, label in ((literal, 'prefix a"b suffix'), (number, "prefix 042 suffix")):
            with self.subTest(term=term):
                result = self.verdict(term, predicate_label=label)
                self.assertEqual(result["semantic_parse"]["status"], "canonical_identity")
                self.assertIn("answer_disclosure", result["reference_checks"])
        self.assertIn('042', literal_surface(number))
        self.assertNotEqual(rdf_term(number), rdf_term(Literal("42", datatype=XSD.integer, normalize=False)))

    def test_predicate_and_class_role_tokens_remain_in_scope(self):
        for text, args in (("predicate", {"predicate_label": "predicate iri aabb"}),
                           ("class", {"class_label": "class iri aacc"})):
            with self.subTest(text=text):
                self.assertEqual(self.verdict(Literal(text), **args)["reference_checks"], ["answer_disclosure"])

    def test_presupposition_and_pre_emission_remain_active(self):
        result = self.verdict(Literal("unrelated"), predicate_label="there is no answer")
        self.assertEqual(result["semantic_parse"]["status"], "canonical_identity")
        self.assertIn("unjustified_presupposition", result["reference_checks"])
        template, frame, lexical, lexicon = self.fixture(predicate_label="alias and suffix")
        sample = rdf_term(URIRef("urn:test:sample"))
        record = {"schema_version": "0.3.0", "instance_id": "synthetic-reference",
                  "template_id": template.template_id, "graph_fingerprint": "synthetic-snapshot",
                  "answer_variables": list(map(str, template.answer_variables)), "parameters": {},
                  "answers": [[rdf_term(Literal("and")), sample]], "answerability": "positive",
                  "answer_graph": {"scope": "synthetic-snapshot", "exhaustive": True,
                                   "triple_count": 1, "triples": [[sample, sample, sample]]},
                  "reference_complete": True,
                  "completeness": dict.fromkeys(("search", "answers", "answer_graph"), "exact"),
                  "verification": {"status": "verified", **dict.fromkeys(
                      ("source_answers_equal", "graph_answers_equal", "witness_union_equal",
                       "source_contains_graph", "size_matches"), True)}}
        self.assertIn("answer_disclosure", _reference_checks(" ".join(e["label"] for e in lexical),
                                                           lexical, record, lexicon))

        class Backend:
            name = "synthetic-never-called"

            def generate(self, *_args, **_kwargs):
                raise AssertionError("Unsafe lexical input reached the backend")

        report = run_instance(template, record, lexicon, Backend(), PipelineConfig(formulations=1))
        self.assertEqual(report["attempts"][0]["generation"]["reason"], "lexical_context_withheld")
        self.assertEqual(report["lexical_context"], [])

    def test_ordered_projection_still_rejects_reversal(self):
        template, frame, lexical, lexicon = self.fixture()
        original = render(frame, lexical)
        forward = " and ".join(frame["answer_variables"])
        reversed_columns = " and ".join(reversed(frame["answer_variables"]))
        reference = {"answers": [[rdf_term(Literal("left answer")), rdf_term(Literal("right answer"))]]}
        result = validate(original.replace(forward, reversed_columns, 1), frame, lexical,
                          contract_of(template, {}), label_cache(lexicon), reference, lexicon)
        self.assertEqual(result["decision"], "reject")
        self.assertIn("answer_projection", result["feedback"])


if __name__ == "__main__":
    unittest.main()

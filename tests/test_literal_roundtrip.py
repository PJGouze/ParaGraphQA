"""Controlled question surfaces reproduce exact RDF literal terms."""
import unittest

from rdflib import Graph, Literal, Namespace, Variable, XSD

from paragraphqa import load_kg
from paragraphqa.patterns.model import Pattern, rdf_term
from paragraphqa.templates import Template
from paragraphqa.templates.reference import instantiate_reference
from paragraphqa.verbalisation.backends import ControlledBackend
from paragraphqa.verbalisation.controlled_language import parse_independent, render
from paragraphqa.verbalisation.lexical_resources import DictionaryEntry, LayeredLexicon
from paragraphqa.verbalisation.lexicon import Lexicon
from paragraphqa.verbalisation.pipeline import PipelineConfig, run_instance
from paragraphqa.verbalisation.semantic import (ParseIssue, compare_contracts, construct_frame, contract_of,
                                                     label_cache, literal_surface)

EX = Namespace("https://example.invalid/")
ANSWER, INPUT = map(Variable, ("answer", "input"))
TEMPLATE = Template(Pattern(((ANSWER, EX.notes, INPUT),)), (ANSWER,), (INPUT,), ())


class LiteralRoundTrip(unittest.TestCase):
    def test_controlled_render_and_parse(self):
        for text in ("tab\tvalue", "escape\x1bvalue", "line\nvalue", "carriage\rreturn", 'a"b', "c\\d", "漢字 é", ""):
            for qualifier in ({}, {"datatype": XSD.string}, {"lang": "fr-CA"}):
                with self.subTest(text=text, qualifier=qualifier):
                    literal = Literal(text, normalize=False, **qualifier)
                    graph = Graph().add((EX.subject, EX.notes, literal))
                    lexicon = LayeredLexicon(graph, dictionary=[
                        DictionaryEntry(EX.notes, "predicate", "notes predicate", "synthetic")])
                    context = label_cache(lexicon)
                    frame, lex = construct_frame(TEMPLATE, {INPUT: literal}, lexicon)
                    prose = render(frame, lex)
                    parsed = parse_independent(prose, context)
                    self.assertEqual(compare_contracts(contract_of(TEMPLATE, {INPUT: literal}), parsed),
                                     "canonical_identity")
                    self.assertEqual([rdf_term(t) for t in parsed.parameters.values()], [rdf_term(literal)])
                    self.assertIn('has "notes predicate" value', prose)
                    self.assertFalse(any(c in prose for c in "\t\n\r"))

    def test_typed_forms_remain_distinct(self):
        context = label_cache(Lexicon(Graph()))
        first = Literal("01", datatype=XSD.integer, normalize=False)
        second = Literal("1", datatype=XSD.integer, normalize=False)
        self.assertNotEqual(literal_surface(first), literal_surface(second))
        for term in (first, second, Literal("1.00", datatype=XSD.decimal, normalize=False)):
            self.assertEqual(rdf_term(context.resolve(literal_surface(term), "entity")), rdf_term(term))

    def test_legacy_invalid_surface_and_native_validation(self):
        term = Literal("alpha\x1bbeta", normalize=False)
        kg = load_kg(Graph().add((EX.subject, EX.notes, term)))
        lexicon = Lexicon(kg.graph)
        with self.assertRaisesRegex(ParseIssue, "unresolved_term") as error:
            label_cache(lexicon).resolve(term.n3(), "entity")
        self.assertEqual(type(error.exception.__cause__).__name__, "JSONDecodeError")
        ref = instantiate_reference(kg, TEMPLATE, {INPUT: term})
        report = run_instance(TEMPLATE, ref, lexicon, ControlledBackend(), PipelineConfig(formulations=1))
        item, = report["candidates"]
        self.assertEqual(item["status"], "accept")
        self.assertEqual(item["validation"]["semantic_parse"]["status"], "canonical_identity")
        self.assertEqual(item["validation"]["reference_checks"], [])

    def test_common_historical_surfaces(self):
        self.assertEqual(literal_surface(Literal("historical wording")), '"historical wording"')
        integer = Literal("01", datatype=XSD.integer, normalize=False)
        self.assertEqual(literal_surface(integer), integer.n3())
        french = Literal("un café", lang="fr")
        self.assertEqual(literal_surface(french), french.n3())


if __name__ == "__main__":
    unittest.main()

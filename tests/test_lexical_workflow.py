"""Optional lexical configuration keeps the RDF snapshot separate."""
import unittest

from rdflib import Graph, Literal, Namespace

from paragraphqa.verbalisation.lexicon import Lexicon
from paragraphqa.verbalisation.semantic import label_cache
from paragraphqa.verbalisation.workflow import vocabulary_for

EX = Namespace("https://example.invalid/")


class TestLexicalWorkflow(unittest.TestCase):
    def test_default_and_optional_overlay(self):
        graph = Graph()
        term, other = EX["id=1"], EX["id=2"]
        graph.add((term, EX.description, Literal("Shared")))
        graph.add((other, EX.description, Literal("Shared")))
        before = set(graph)
        self.assertIs(type(vocabulary_for(graph)), Lexicon)
        self.assertEqual(vocabulary_for(graph).resolve(term, "entity").source, "formal_fallback")
        overlay = vocabulary_for(graph, lexical={"label_properties": [str(EX.description)]})
        context = label_cache(overlay)
        self.assertNotEqual(overlay.resolve(term, "entity").text, overlay.resolve(other, "entity").text)
        for node in term, other:
            self.assertEqual(context.resolve(overlay.resolve(node, "entity").text, "entity"), node)
        overlay = vocabulary_for(graph, lexical={"dictionary": [
            {"term": str(term), "role": "entity", "text": "record one", "source": "fixture"}]})
        self.assertEqual(label_cache(overlay).resolve("record one", "entity"), term)
        self.assertEqual(set(graph), before)


if __name__ == "__main__":
    unittest.main()

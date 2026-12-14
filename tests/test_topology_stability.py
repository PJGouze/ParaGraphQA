"""Cross-process regression for topology and formal identity."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

from rdflib import URIRef, Variable

from paragraphqa.patterns.model import Pattern
from paragraphqa.templates import Template

P, Q = map(URIRef, ("urn:test:p", "urn:test:q"))
EDGES = ((0, 1), (0, 2), (3, 0), (3, 4), (3, 5))


def make(edges=EDGES, names="abcdef"):
    nodes = tuple(map(Variable, names))
    pattern = Pattern(tuple((nodes[a], P, nodes[b]) for a, b in edges), root=nodes[0])
    return pattern, nodes


def identities(pattern, nodes):
    template = Template(pattern, (nodes[1], nodes[2]), (nodes[0],), nodes[3:])
    return (pattern.topology_ids(), pattern.ids(lexical_tiebreak=True)["semantic_pattern_id"], template.template_id)


class TestTopology(unittest.TestCase):
    def test_hash_seed_and_renaming(self):
        results = []
        script = Path(__file__).resolve()
        for seed in ("0", "42", "831"):
            env = dict(os.environ, PYTHONHASHSEED=seed)
            results.append(subprocess.check_output([sys.executable, "-B", str(script), "--ids"], env=env))
        self.assertEqual(len(set(results)), 1)

    def test_distinctions_and_legacy_envelope(self):
        path, nodes = make(((0, 1), (1, 2)), "abc")
        fork, _ = make(((0, 1), (2, 1)), "abc")
        parallel = Pattern(path.triples + ((nodes[0], Q, nodes[1]),))
        relabel = Pattern(tuple((s, Q, o) for s, _, o in path.triples))
        a, b = path.topology_ids(), fork.topology_ids()
        self.assertEqual(a["undirected_topology_id"], b["undirected_topology_id"])
        self.assertNotEqual(a["directed_topology_id"], b["directed_topology_id"])
        self.assertNotEqual(a["undirected_topology_id"], parallel.topology_ids()["undirected_topology_id"])
        self.assertNotEqual(a["undirected_topology_id"],
                            Pattern(path.triples + ((nodes[0], P, nodes[0]),)).topology_ids()["undirected_topology_id"])
        self.assertEqual(path.topology_ids(), relabel.topology_ids())
        self.assertNotEqual(path.ids()["semantic_pattern_id"], relabel.ids()["semantic_pattern_id"])
        pattern, nodes = make()
        template = Template(pattern, (nodes[1], nodes[2]), (nodes[0],), nodes[3:])
        doc = template.to_document()
        old = doc | {"topology_identity_version": "1", "directed_topology_id": "dtop-v1-" + "0" * 24,
                     "undirected_topology_id": "utop-v1-" + "0" * 24}
        self.assertEqual(Template.from_document(old).to_document(), doc)
        with self.assertRaises(ValueError):
            Template.from_document(doc | {"undirected_topology_id": "utop-v2-" + "0" * 24})


if __name__ == "__main__":
    if "--ids" in sys.argv:
        for edges in (EDGES, EDGES + tuple((b, a) for a, b in EDGES)):
            expected = identities(*make(edges))
            for _ in range(10):
                assert identities(*make(edges)) == expected
                assert identities(*make(edges[::-1], "zyxwvu")) == expected
            print(expected)
    else:
        unittest.main()

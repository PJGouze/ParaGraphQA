"""Generate snapshot-scoped exploration graphs with independent answer checks."""
from collections import Counter
from dataclasses import dataclass, field
from math import ceil, isfinite
from random import Random

from rdflib import Graph, RDF, Variable

from ..snapshot_identity import require_same
from ..patterns.model import decode_term, rdf_term
from ..templates.reference import ReferenceBudget, _oracle_bindings, verify_reference
from ..validation import triple_order

STRATEGIES = ("random", "neighborhood", "semantic", "join")


@dataclass(frozen=True)
class ContextConfig:
    sizes: tuple[int, ...] = ()
    depth: int = 1
    weights: dict = field(default_factory=lambda: dict.fromkeys(STRATEGIES, 1))
    seed: int = 14
    min_distractor_fraction: float = 0

    def __post_init__(self):
        object.__setattr__(self, "sizes", tuple(self.sizes))
        if (any(type(n) is not int or n < 0 for n in self.sizes)
                or self.sizes != tuple(sorted(set(self.sizes)))):
            raise ValueError("Context sizes must be distinct increasing nonnegative integers")
        if type(self.depth) is not int or self.depth < 0 or type(self.seed) is not int:
            raise ValueError("Invalid neighborhood depth or seed")
        if (set(self.weights) - set(STRATEGIES)
                or any(not isfinite(n) or n < 0 for n in self.weights.values())
                or not any(self.weights.values())):
            raise ValueError("Use finite nonnegative strategy weights with a positive total")
        if not 0 <= self.min_distractor_fraction < 1:
            raise ValueError("Minimum distractor fraction must be in [0, 1)")


def decode_rows(rows):
    return {tuple(map(decode_term, row)) for row in rows}


def encode_rows(rows):
    return [list(map(rdf_term, row)) for row in sorted(rows, key=triple_order)]


def _graph(rows):
    graph = Graph()
    for row in rows:
        graph.add(row)
    return graph


class Exploration:
    def __init__(self, kg, config=None, budget=None):
        self.kg = kg
        self.config = config or ContextConfig()
        self.budget = budget or ReferenceBudget()
        self.source_order = sorted(kg.graph, key=triple_order) if self.config.sizes else []

    def build(self, template, reference):
        require_same(reference, self.kg.metadata)
        if reference["graph_fingerprint"] != self.kg.metadata["graph_sha256"]:
            raise ValueError("Reference belongs to a different snapshot")
        graph, config = self.kg.graph, self.config
        params = {Variable(k): decode_term(v) for k, v in reference["parameters"].items()}
        answers = decode_rows(reference["answers"])
        evidence = decode_rows(reference["answer_graph"]["triples"])
        checks = verify_reference(graph, template, params, answers, evidence, self.budget)
        if not all(checks.values()):
            raise ValueError(f"Reference differs from snapshot for {reference['instance_id']}")
        if not config.sizes:
            return []
        rng = Random(f"{config.seed}:{reference['instance_id']}")
        perturbation = reference.get("perturbation", {})
        parent = {decode_term(v) for v in perturbation.get("parent_parameters", {}).values()}
        anchors = set(params.values()) | parent | {t for s, _, o in evidence for t in (s, o)}
        frontier, seen, local = anchors, set(anchors), set()
        for _ in range(config.depth):
            edges = {row for term in frontier for pattern in ((term, None, None), (None, None, term))
                     for row in graph.triples(pattern)}
            local.update(edges)
            frontier = {t for s, _, o in edges for t in (s, o)} - seen
            seen.update(frontier)

        predicates = {p for _, p, _ in template.triples}
        classes = {o for _, p, o in template.triples if p == RDF.type and not isinstance(o, Variable)}
        for term in anchors:
            classes.update(graph.objects(term, RDF.type))
        related = {s for cls in classes for s in graph.subjects(RDF.type, cls)}
        semantic = {row for p in predicates for row in graph.triples((None, p, None))}
        semantic.update(row for term in related for row in graph.triples((term, None, None)))
        occurrences = Counter(t for s, _, o in template.triples for t in (s, o) if isinstance(t, Variable))
        join = set()
        for s, p, o in template.triples:
            for index, term in ((0, s), (2, o)):
                if occurrences[term] < 2:
                    continue
                join.update(row for row in graph.triples((None, p, None))
                            if row[index] in seen or row[2 - index] in anchors)
        pools = {"random": self.source_order, "neighborhood": local, "semantic": semantic, "join": join}
        selected = set(evidence)
        attribution = {}
        queues = {}
        for name in STRATEGIES:
            if config.weights.get(name, 0):
                rows = list(pools[name]) if name == "random" else sorted(pools[name], key=triple_order)
                rng.shuffle(rows)
                queues[name] = rows

        # Give each verified negative at least one source fact tied to its anchors or motif when available.
        if not evidence:
            anchored = {row for term in anchors for shape in ((term, None, None), (None, None, term))
                        for row in graph.triples(shape)}
            options = anchored or semantic
            if not options:
                raise ValueError(f"No anchor or motif facts for negative {reference['instance_id']}")
            row = rng.choice(sorted(options, key=triple_order))
            selected.add(row)
            attribution[row] = "negative_anchor" if anchored else "negative_motif"

        contexts = []
        for requested in config.sizes:
            target = max(requested, ceil(len(evidence) / (1 - config.min_distractor_fraction)),
                         int(not evidence))
            while len(selected) < target and queues:
                names = tuple(queues)
                name = rng.choices(names, weights=[config.weights[k] for k in names])[0]
                queue = queues[name]
                while queue and queue[-1] in selected:
                    queue.pop()
                if not queue:
                    del queues[name]
                    continue
                row = queue.pop()
                selected.add(row)
                attribution[row] = name
            projected = {tuple(b[v] for v in template.answer_variables)
                         for b in _oracle_bindings(_graph(selected), template, params, self.budget)}
            if projected != answers or not evidence <= selected or any(row not in graph for row in selected):
                raise ValueError(f"Invalid context for {reference['instance_id']}")
            contexts.append({
                "triples": encode_rows(selected),
                "provenance": [{"triple": list(map(rdf_term, row)), "strategy": attribution[row]}
                               for row in sorted(attribution, key=triple_order)],
                "requested": requested, "target": target, "deficit": target - len(selected),
                "distractor_fraction": len(attribution) / len(selected) if selected else None,
            })
        return contexts

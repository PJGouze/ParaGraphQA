"""Answer-blind KGQA baselines with a bounded local conjunctive executor."""
import json
from time import perf_counter

import rdflib
from rdflib import RDF, Variable
from pyparsing import ParseBaseException

from .complexity import contract as sparql_contract
from .kgqa import prediction
from ..patterns.model import Guard, decode_term, rdf_term
from ..validation import guard_accepts
from ..verbalisation.backends import OllamaBackend
from ..verbalisation.controlled_language import parse_independent
from ..verbalisation.lexicon import Lexicon, NOBEL_CATEGORY_POLICY
from ..verbalisation.semantic import Contract, ParseIssue, label_cache

# Public lexicon for parameter role names used by the ORG and Nobel interfaces.
ROLE_NAMES = {"member": "personne", "organization": "departement", "role": "role",
              "year": "annee", "category": "categorie", "nobelprize": "prix",
              "laureateaward": "prix"}


def _local(predicate):
    return str(predicate).rsplit("/", 1)[-1].rsplit("#", 1)[-1].casefold()


class PublicLinker:
    def __init__(self, public_graph, anchors=()):
        lexicon = Lexicon(public_graph, alias_policy=NOBEL_CATEGORY_POLICY)
        lexicon.entity_iris.update(term for term in anchors if isinstance(term, rdflib.URIRef))
        self.context = label_cache(lexicon)

    def parse(self, question):
        return parse_independent(question, self.context)

    def slots(self, parsed):
        roles = {}
        for variable in parsed.parameters:
            names = {ROLE_NAMES[_local(p)] for s, p, o in parsed.triples if _local(p) in ROLE_NAMES
                     and variable in (s, o)}
            roles[variable] = next(iter(names)) if len(names) == 1 else str(variable)
        if len(set(roles.values())) != len(roles):
            raise ParseIssue("ambiguous_role")
        return roles

    def link(self, question):
        parsed = self.parse(question)
        roles = self.slots(parsed)
        return {role: rdf_term(parsed.parameters[var]) for var, role in roles.items()}, parsed


def _witnesses(graph, contract, *, max_steps, seconds):
    """Join triple patterns locally and retain the evidence of each complete match."""
    started = perf_counter()
    steps = 0
    answers, evidence = set(), set()
    guards = [Guard(*row) for row in contract.guards]

    def visit(patterns, bound, witness):
        nonlocal steps
        if perf_counter() - started > seconds:
            raise TimeoutError("wall_time")
        if not patterns:
            if all(guard_accepts(g, bound[g.variable]) for g in guards):
                answers.add(tuple(bound[v] for v in contract.columns))
                evidence.update(witness)
            return
        current = max(patterns, key=lambda p: sum(not isinstance(t, Variable) or t in bound for t in p))
        remaining = list(patterns)
        remaining.remove(current)
        lookup = tuple(bound.get(t) if isinstance(t, Variable) else t for t in current)
        for hit in graph.triples(lookup):
            steps += 1
            if steps > max_steps:
                raise TimeoutError("join_steps")
            binding = bound.copy()
            for node, val in zip(current, hit):
                if isinstance(node, Variable) and binding.setdefault(node, val) != val:
                    break
            else:
                visit(remaining, binding, (*witness, hit))
    visit(contract.triples, contract.parameters, ())
    return answers, evidence, steps


class NeighborhoodBaseline:
    name = "lexical-neighborhood"

    def __init__(self, *, depth=3, max_steps=100_000, seconds=3):
        self.depth, self.max_steps, self.seconds = depth, max_steps, seconds
        self._source = self._linker = None

    def predict(self, item):
        started = perf_counter()
        try:
            supplied = {k: decode_term(v) for k, v in item.parameters.items()}
            if self._source is not item.graph:
                self._linker = PublicLinker(item.graph)
                self._source = item.graph
            anchors = {t for t in supplied.values() if isinstance(t, rdflib.URIRef)}
            linker = self._linker
            if anchors - linker.context.lexicon.entity_iris:
                linker = PublicLinker(item.graph, anchors)
            parsed = linker.parse(item.question)
            roles = linker.slots(parsed)
            bindings = {}
            for var, role in roles.items():
                if role in supplied:
                    bindings[var] = supplied[role]
                elif parsed.parameters[var] in supplied.values():
                    # Role aliases may differ from the oracle interface. Match by exact term identity.
                    bindings[var] = parsed.parameters[var]
                else:
                    raise ParseIssue("unresolved_parameter_role")
            graph = rdflib.Graph()
            predicates = {p for _, p, _ in parsed.triples}
            graph_size = 0
            if not bindings:
                for p in predicates:
                    for row in item.graph.triples((None, p, None)):
                        graph.add(row)
                        graph_size += 1
            else:
                frontier, seen = set(bindings.values()), set(bindings.values())
                for _ in range(self.depth):
                    for term in frontier:
                        for p in predicates:
                            for shape in ((term, p, None), (None, p, term)):
                                for row in item.graph.triples(shape):
                                    graph.add(row)
                                    graph_size += 1
                    if graph_size > self.max_steps or perf_counter() - started > self.seconds:
                        raise TimeoutError("retrieval_budget")
                    nearby = {t for s, p, o in graph if p != RDF.type for t in (s, o)}
                    frontier = nearby - seen
                    seen.update(frontier)
            if graph_size > self.max_steps:
                raise TimeoutError("retrieval_budget")
            bound = Contract(parsed.columns, bindings, parsed.triples, parsed.guards)
            answers, evidence, steps = _witnesses(graph, bound, max_steps=self.max_steps,
                                                  seconds=self.seconds - (perf_counter() - started))
        except ParseIssue as error:
            return prediction("abstained", reason=str(error), seconds=perf_counter() - started)
        except TimeoutError as error:
            return prediction("timeout", reason=str(error), seconds=perf_counter() - started)
        return prediction("answered", answers, evidence, retrieved_triples=len(graph), join_steps=steps,
                          seconds=perf_counter() - started)


class LocalSparqlBaseline:
    """Accept only local BGP SELECT statements with at most one single-row VALUES."""
    name = "local-ollama-sparql"

    def __init__(self, model, *, endpoint="http://127.0.0.1:11434", max_steps=100_000, seconds=3):
        self.model = OllamaBackend(model, endpoint=endpoint, timeout=30, temperature=0, max_tokens=384)
        self.max_steps, self.seconds = max_steps, seconds

    def predict(self, item):
        from urllib.error import URLError

        started = perf_counter()
        if self.model.revision is None:
            try:
                self.model.verify_local()
            except (OSError, ValueError, URLError) as error:
                return prediction("blocked", reason=str(error), seconds=perf_counter() - started)
        schemas = sorted({str(p) for _, p, _ in item.graph})
        classes = sorted({str(c) for c in item.graph.objects(None, RDF.type)})
        payload = {"question": item.question, "parameters": item.parameters,
                   "public_predicates": schemas[:80], "public_classes": classes[:80]}
        try:
            response = self.model._request("/api/generate", {
                "model": self.model.model, "stream": False,
                "options": {"seed": 14, "temperature": 0, "num_predict": 384},
                "prompt": "Return one SPARQL SELECT query with basic triple patterns and optional single-row VALUES. "
                          "Keep answer columns in question order, and return no markdown.\n" + json.dumps(payload),
            })
        except (OSError, URLError, ValueError) as error:
            return prediction("error", reason=str(error), seconds=perf_counter() - started)
        query = response.get("response", "").strip()
        try:
            if response.get("done_reason") == "length" or not 0 < len(query) <= 8192:
                raise ValueError("truncated_or_missing_query")
            triples, tables, columns = sparql_contract(query, distinct=True)
            if len(tables) > 1 or any(len(table) != 1 for table in tables) or len(triples) > 24:
                raise ValueError("unsupported_values_or_bgp")
            params = tables[0][0] if tables else {}
            variables = {t for row in triples for t in row if isinstance(t, Variable)}
            if not columns or not set(columns) <= variables or any(not isinstance(p, rdflib.URIRef) for _, p, _ in triples):
                raise ValueError("unsupported_projection")
            if any(not isinstance(t, (rdflib.URIRef, rdflib.Literal)) for t in params.values()):
                raise ValueError("unsupported_values")
            answers, evidence, steps = _witnesses(item.graph, Contract(tuple(columns), params, tuple(triples)),
                                                  max_steps=self.max_steps, seconds=self.seconds)
        except TimeoutError as error:
            return prediction("timeout", reason=str(error), query=query, seconds=perf_counter() - started)
        except (KeyError, TypeError, ValueError, ParseBaseException) as error:
            return prediction("error", reason=str(error), query=query, seconds=perf_counter() - started)
        return prediction("answered", answers, evidence, query=query, revision=self.model.revision, join_steps=steps,
                          seconds=perf_counter() - started)

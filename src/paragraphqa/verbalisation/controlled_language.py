"""Controlled English renderer, independently parsed against a public label context."""
from collections import Counter
import json
import re

from rdflib import RDF, Variable

from ..patterns.model import Guard
from .semantic import Contract, ParseIssue

ITEM = r"item [A-Z][A-Z0-9]*"
QUOTED = r'"(?:\\.|[^"\\])*"'
ENTITY = rf'(?:{ITEM}|{QUOTED})'
HEADS = ("Which values for ", "Which results for ")
TAIL = " satisfy these conditions: "
CONDITIONAL_HEAD = "What are the values of "
CONDITIONAL_TAIL = " under these conditions: "
PATTERNS = (
    ("parameter", re.compile(rf"({ITEM}) is the value ({QUOTED})", re.I)),
    ("type", re.compile(rf"({ENTITY}) is of type ({QUOTED})", re.I)),
    ("relation", re.compile(rf"({ENTITY}) has ({QUOTED}) value ({ENTITY})", re.I)),
    ("guard", re.compile(rf"({ITEM}) satisfies RDF condition ({QUOTED})", re.I)),
)

def _quoted(text):
    return json.dumps(text, ensure_ascii=False)

def _surface(frame, lexical):
    labels = {(item["term"]["kind"], item["term"]["value"], item["term"].get("datatype"),
               item["term"].get("language"), item["role"]): item for item in lexical}

    def term(value, role):
        if value["kind"] == "variable":
            return value["value"]
        record = labels[(value["kind"], value["value"], value.get("datatype"), value.get("language"), role)]
        if record["ambiguous"]:
            raise ParseIssue("ambiguous_entity")
        if value["kind"] == "bnode" or value["kind"] == "iri" and record["source"] == "formal_fallback":
            raise ParseIssue("unresolved_term")
        return _quoted(record["label"])

    clauses = []
    for obligation in frame["obligations"]:
        kind = obligation["kind"]
        if kind == "parameter":
            clauses.append((kind, f'{obligation["variable"]} is the value {term(obligation["term"], "entity")}'))
        elif kind == "relation":
            s, p, o = obligation["triple"]
            clauses.append((kind, f'{term(s,"entity")} has {term(p,"predicate")} value {term(o,"entity")}'))
        elif kind == "type":
            s, _, o = obligation["triple"]
            clauses.append((kind, f'{term(s,"entity")} is of type {term(o,"class")}'))
        elif kind == "guard":
            value = _quoted(obligation["guard"] + ":" + obligation["value"])
            clauses.append((kind, f'{obligation["variable"]} satisfies RDF condition {value}'))
    return tuple(frame["answer_variables"]), clauses


def render(frame, lexical, *, variant=0):
    columns, clauses = _surface(frame, lexical)
    shift = variant // 2 % max(1, len(clauses))
    ordered = clauses[shift:] + clauses[:shift]
    if variant % 2:
        ordered = list(reversed(ordered))
    return HEADS[variant % 2] + " and ".join(columns) + TAIL + "; ".join(c for _, c in ordered) + "?"


def _segments(question):
    question = question.strip()
    head = next((h for h in (*HEADS, CONDITIONAL_HEAD) if question.casefold().startswith(h.casefold())), None)
    if not head or not question.endswith("?"):
        raise ParseIssue("unsupported_surface")
    tail = CONDITIONAL_TAIL if head == CONDITIONAL_HEAD else TAIL
    pieces = re.split(re.escape(tail), question[len(head):-1], maxsplit=1, flags=re.I)
    if len(pieces) != 2:
        raise ParseIssue("unsupported_surface")
    raw_columns = re.split(r" and ", pieces[0], flags=re.I)
    if not raw_columns or any(not re.fullmatch(ITEM, c, re.I) for c in raw_columns):
        raise ParseIssue("unsupported_surface")
    columns = tuple(c.lower() for c in raw_columns)
    if len(set(columns)) != len(columns):
        raise ParseIssue("answer_projection")
    body = pieces[1]
    starts, start = [], 0
    for hit in re.finditer(rf"{QUOTED}|;", body):
        if hit.group() == ";":
            starts.append(body[start:hit.start()].strip())
            start = hit.end()
    starts.append(body[start:].strip())
    return columns, starts


def parse_independent(question, context):
    columns, clauses = _segments(question)
    bindings, triples, guards = {}, set(), set()

    def node(text, role="entity"):
        return context.resolve(json.loads(text), role) if text.startswith('"') else Variable(text.lower())

    for clause in clauses:
        for kind, pattern in PATTERNS:
            match = pattern.fullmatch(clause)
            if match:
                break
        else:
            raise ParseIssue("unsupported_surface")
        parts = match.groups()
        if kind == "parameter":
            variable, value = node(parts[0]), node(parts[1])
            if variable in bindings and bindings[variable] != value:
                raise ParseIssue("inconsistent_parameter")
            bindings[variable] = value
        elif kind == "relation":
            triples.add((node(parts[0]), node(parts[1], "predicate"), node(parts[2])))
        elif kind == "type":
            triples.add((node(parts[0]), RDF.type, node(parts[1], "class")))
        else:
            name, marker, value = json.loads(parts[1]).partition(":")
            if not marker:
                raise ParseIssue("unsupported_guard")
            try:
                guard = Guard(node(parts[0]), name, value)
            except ValueError as error:
                raise ParseIssue("unsupported_guard") from error
            guards.add((guard.variable, guard.kind, guard.value))
    columns = tuple(map(Variable, columns))
    variables = {t for triple in triples for t in triple if isinstance(t, Variable)}
    if (not set(columns) <= variables or set(columns) & bindings.keys() or not bindings.keys() <= variables
            or any(v not in variables for v, _, _ in guards)):
        raise ParseIssue("answer_projection")
    if len(variables) > 8:
        raise ParseIssue("unsupported_surface")
    return Contract(columns, bindings, tuple(triples), tuple(guards))


def textual_entailment(question, frame, lexical):
    """Bidirectional textual obligation check for the controlled surface grammar."""
    try:
        cols, expected = _surface(frame, lexical)
        actual_cols, actual = _segments(question)
    except ParseIssue as error:
        return {"status": "undetermined", "codes": [str(error)]}
    surface = lambda text: " ".join(text.split()).casefold()
    expected_by_text = {surface(text): kind for kind, text in expected}
    want = Counter(surface(text) for _, text in expected)
    got = Counter(surface(text) for text in actual)
    codes = []
    if tuple(c.lower() for c in cols) != actual_cols:
        codes.append("answer_projection")
    missing, extra = want - got, got - want
    if missing:
        codes.append("missing_constraint")
    if extra:
        codes.append("additional_constraint")
    if any(expected_by_text[txt] == "type" for txt in missing):
        codes.append("type_constraint")
    if missing and extra:
        # Swapped endpoints, or a shared item renamed on just one edge.
        relation = PATTERNS[2][1]
        for left in missing:
            a = relation.fullmatch(left)
            if not a:
                continue
            for right in extra:
                b = relation.fullmatch(right)
                if not b or a[2] != b[2]:
                    continue
                if a[1] == b[3] and a[3] == b[1]:
                    codes.append("relation_direction")
                if (a[1] == b[1]) != (a[3] == b[3]):
                    codes.append("shared_identity")
    return {"status": "reject" if codes else "accept", "codes": sorted(set(codes))}

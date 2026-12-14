"""Answer-blind frames and canonical comparison for instantiated conjunctive contracts."""
from collections import defaultdict
from dataclasses import dataclass

from dataclasses import replace
from hashlib import sha256
import json
import re

from rdflib import RDF, XSD, Literal, Variable

from ..patterns.canonicalization import canonical
from ..patterns.model import decode_term, rdf_term
from ..templates.canonicalization import _canonical
from ..templates.compilation import check_parameters
from .lexicon import key


@dataclass(frozen=True)
class Contract:
    columns: tuple
    parameters: dict
    triples: tuple
    guards: tuple = ()


def contract_of(template, parameters):
    check_parameters(template, parameters)
    guards = tuple((g.variable, g.kind, g.value) for g in template.guards)
    return Contract(template.answer_variables, dict(parameters), template.triples, guards)


def _public_label(lexicon, term, role):
    label = lexicon.resolve(term, role)
    # Nobel compound award titles can state laureate, year and category. Use the
    # same snapshot-independent alias for every award input in this vocabulary.
    if role == "entity" and str(term).startswith((
        "http://data.nobelprize.org/resource/nobelprize/",
        "http://data.nobelprize.org/resource/laureateaward/",
    )):
        suffix = sha256(str(term).encode()).hexdigest()[:10]
        provenance = ({"kind": "disambiguated_alias", "resource": "historical_award_alias_v1",
                       "subject": str(term), "base": label.provenance}
                      if label.provenance is not None else None)
        return replace(label, text=f"award reference {suffix}", source="opaque_award_alias",
                       annotation=None, language=None, ambiguous_with=(), provenance=provenance)
    return label


def literal_surface(term):
    """Serialize a literal with the JSON-string grammar used by ParserContext."""
    quoted = json.dumps(str(term), ensure_ascii=False)
    if term.language:
        return f"{quoted}@{term.language}"
    if term.datatype is not None:
        return f"{quoted}^^{term.datatype.n3()}"
    return quoted


def construct_frame(template, parameters, lexicon):
    native = contract_of(template, parameters)
    _, mapping = _canonical(template)
    names = {v: "item " + chr(65 + i) for i, v in enumerate(sorted(mapping, key=mapping.get))}
    params = {names[v]: rdf_term(term) for v, term in parameters.items()}
    columns = [names[v] for v in native.columns]
    existential = sorted(names[v] for v in template.existential_variables)
    obligations, incidences, allowed = [], defaultdict(list), {}

    def add(kind, **data):
        name = f"o{len(obligations) + 1}"
        obligations.append(dict(id=name, kind=kind, **data))
        return name

    def term_document(term, role):
        if isinstance(term, Variable):
            return {"kind": "variable", "value": names[term]}
        encoded = rdf_term(term)
        label = _public_label(lexicon, term, role)
        allowed[(term.n3(), role)] = {"term": encoded, "role": role, "label": literal_surface(term) if isinstance(term, Literal) else label.text,
                                      "source": label.source, "language": label.language,
                                      "ambiguous": bool(label.ambiguous_with)}
        if label.provenance is not None:
            allowed[(term.n3(), role)]["provenance"] = label.provenance
        return encoded

    for position, v in enumerate(columns):
        add("answer", variable=v, position=position, scope="semantic")
    for v, term in sorted(parameters.items(), key=lambda row: names[row[0]]):
        add("parameter", variable=names[v], term=term_document(term, "entity"), scope="semantic")
    for s, predicate, o in sorted(native.triples, key=lambda row: tuple(
            names[t] if isinstance(t, Variable) else t.n3() for t in row)):
        typed = (s, predicate, o) in template.pattern.types
        encoded = [term_document(s, "entity"),
                   rdf_term(predicate) if typed else term_document(predicate, "predicate"),
                   term_document(o, "class" if typed else "entity")]
        id_ = add("type" if typed else "relation", triple=encoded, direction="subject_to_object", scope="semantic")
        for index, term in enumerate((s, predicate, o)):
            if isinstance(term, Variable):
                incidences[names[term]].append({"obligation": id_, "position": index})
    for variable, kind, value in sorted(native.guards, key=lambda g: (names[g[0]], *g[1:])):
        add("guard", variable=names[variable], guard=kind, value=value,
            scope="rdf_representation_effective")
    for v, occurrences in sorted(incidences.items()):
        if len(occurrences) > 1:
            add("coreference", variable=v, occurrences=occurrences, scope="semantic")
    return {"schema_version": "0.5.0", "answer_variables": columns, "parameters": params,
            "existential_variables": existential, "obligations": obligations,
            "variable_interpretation": "Different variables can denote the same RDF term."}, [
                allowed[k] for k in sorted(allowed)]


def read_frame(frame):
    """Independently recover the contract and check redundant role and join information."""
    def term(t):
        return Variable(t["value"]) if t["kind"] == "variable" else decode_term(t)

    obs = frame["obligations"]
    if len({o["id"] for o in obs}) != len(obs):
        raise ValueError("Repeated obligation ID")
    columns = tuple(Variable(v) for v in frame["answer_variables"])
    slots = sorted((o["position"], Variable(o["variable"])) for o in obs if o["kind"] == "answer")
    parameters = {Variable(v): term(t) for v, t in frame["parameters"].items()}
    param_obligations = {Variable(o["variable"]): term(o["term"]) for o in obs if o["kind"] == "parameter"}
    if slots != list(enumerate(columns)) or parameters != param_obligations:
        raise ValueError("Role obligations differ from the frame")
    triples, joins = [], defaultdict(list)
    for o in obs:
        if o["kind"] in ("relation", "type"):
            row = tuple(map(term, o["triple"]))
            if o["direction"] != "subject_to_object" or (o["kind"] == "type" and row[1] != RDF.type):
                raise ValueError("Invalid relation or type obligation")
            triples.append(row)
            for i, node in enumerate(row):
                if isinstance(node, Variable):
                    joins[node].append({"obligation": o["id"], "position": i})
    declared = {Variable(v): o["occurrences"] for o in obs if o["kind"] == "coreference"
                for v in (o["variable"],)}
    expected = {v: occurrences for v, occurrences in joins.items() if len(occurrences) > 1}
    existentials = set(joins) - set(columns) - set(parameters)
    if declared != expected or existentials != set(map(Variable, frame["existential_variables"])):
        raise ValueError("Shared identity or existential roles differ from the frame")
    guards = tuple((Variable(o["variable"]), o["guard"], o["value"]) for o in obs if o["kind"] == "guard")
    return Contract(columns, parameters, tuple(triples), guards)


def signature(contract, *, grounded=False):
    """Canonical identity or fully bound BGP identity, preserving answer positions."""
    colors = [(v, f"answer:{i}") for i, v in enumerate(contract.columns)]
    guards = []
    for v, kind, value in contract.guards:
        if not grounded or v not in contract.parameters:
            guards.append((v, f"guard:{kind}:{value.lower() if kind == 'language' else value}"))
        else:
            from ..patterns.model import Guard
            from ..validation import guard_accepts

            if not guard_accepts(Guard(v, kind, value), contract.parameters[v]):
                return ("unsatisfiable_guard",)
    if grounded:
        triples = [tuple(contract.parameters.get(t, t) for t in row) for row in contract.triples]
    else:
        triples = contract.triples
        colors.extend((v, "bound:" + term.n3()) for v, term in contract.parameters.items())
    return canonical(triples, guards=colors + guards, lexical_tiebreak=True)


def _ground_triples(contract):
    return {tuple(contract.parameters.get(term, term) for term in row) for row in contract.triples}


def _has_homomorphism(source, target, *, limit=20_000):
    """Match source atoms into the canonical database of target, fixing output slots."""
    binding = dict(zip(source.columns, target.columns, strict=True))
    indexed = defaultdict(list)
    for row in sorted(_ground_triples(target), key=lambda row: tuple(v.n3() for v in row)):
        indexed[row[1]].append(row)
    atoms = sorted(_ground_triples(source), key=lambda r: (len(indexed[r[1]]), tuple(t.n3() for t in r)))
    states = 0

    def match(index, mapped):
        nonlocal states
        if index == len(atoms):
            return True
        atom = atoms[index]
        for row in indexed[atom[1]]:
            states += 1
            if states > limit:
                return None
            values = mapped.copy()
            for term, value in zip(atom, row):
                if isinstance(term, Variable):
                    if values.setdefault(term, value) != value:
                        break
                elif term != value:
                    break
            else:
                result = match(index + 1, values)
                if result is not False:
                    return result
        return False

    return match(0, binding)


def compare_contracts(expected, candidate):
    if len(expected.columns) != len(candidate.columns):
        return "semantic_difference"
    if signature(expected) == signature(candidate):
        return "canonical_identity"
    if signature(expected, grounded=True) == signature(candidate, grounded=True):
        return "demonstrated_equivalence"
    if expected.guards or candidate.guards:
        return "undetermined"
    forward = _has_homomorphism(expected, candidate)
    backward = _has_homomorphism(candidate, expected)
    if forward is False or backward is False:
        return "semantic_difference"
    if forward and backward:
        return "demonstrated_equivalence"
    return "undetermined"


def label_cache(lexicon):
    """Independent parser context: public RDF terms and labels, never a target frame."""
    return ParserContext(lexicon)


class ParserContext:
    def __init__(self, lexicon):
        self.lexicon = lexicon
        self.labels = {}

    def resolve(self, text, role):
        from rdflib import URIRef

        if role not in self.labels:
            index = defaultdict(set)
            terms = (map(URIRef, self.lexicon.predicate_iris) if role == "predicate" else
                     map(URIRef, self.lexicon.class_iris) if role == "class" else self.lexicon.entity_iris)
            for term in terms:
                label = _public_label(self.lexicon, term, role)
                index[key(label.text)].add(term)
                index[key(label.text)].update(map(URIRef, label.ambiguous_with))
                unqualified = self.lexicon.unqualified_label(term, role)
                if unqualified:
                    index[key(unqualified)].add(term)
                    alternatives = self.lexicon.local_labels[key(unqualified)] | set(self.lexicon.collisions(unqualified))
                    index[key(unqualified)].update(map(URIRef, alternatives))
            self.labels[role] = index
        values = self.labels[role].get(key(text), set())
        if len(values) > 1:
            raise ParseIssue("ambiguous_entity")
        if values:
            return next(iter(values))
        # Parse literals without RDFLib datatype normalization.
        if role == "entity":
            if re.fullmatch(r"-?\d+(?:\.\d+)?", text):
                datatype = XSD.decimal if "." in text else XSD.integer
                return Literal(text, datatype=datatype, normalize=False)
            if text.startswith('"'):
                try:
                    value, end = json.JSONDecoder().raw_decode(text)
                    suffix = text[end:]
                    if not suffix:
                        return Literal(value)
                    if re.fullmatch(r"@[A-Za-z]+(?:-[A-Za-z0-9]+)*", suffix):
                        return Literal(value, lang=suffix[1:], normalize=False)
                    if suffix.startswith("^^<") and suffix.endswith(">"):
                        return Literal(value, datatype=URIRef(suffix[3:-1]), normalize=False)
                except (ValueError, KeyError) as error:
                    raise ParseIssue("unresolved_term") from error
        raise ParseIssue("unresolved_term")


class ParseIssue(ValueError):
    pass

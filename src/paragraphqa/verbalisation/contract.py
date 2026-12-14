"""Answer-blind inputs and traceable semantic frames."""

from dataclasses import dataclass

from rdflib import RDF, URIRef, Variable

from ..evaluation.complexity import contract as parse_query
from ..patterns.model import decode_term, rdf_term

VERSION = "0.1.0"


@dataclass(frozen=True)
class Grounding:
    instance_id: str
    template_id: str
    graph_fingerprint: str
    answer_variable: str
    parameters: dict
    answer_query: str | None = None
    answer_variables: tuple[str, ...] = ()

    @classmethod
    def from_instance(cls, record):
        """Project archive records at the boundary. Gold answers and proofs are excluded."""
        columns = tuple(record.get("answer_variables", ()))
        return cls(record["instance_id"], record["template_id"], record["graph_fingerprint"],
                   record.get("answer_variable", columns[0] if len(columns) == 1 else ""),
                   record["parameters"], record.get("answer_query"), columns)


def _ordered(rows):
    return sorted(rows, key=lambda row: tuple(term.n3() for term in row))


def _parts(grounding, template):
    params = {Variable(key): decode_term(value) for key, value in grounding.parameters.items()}
    answer = Variable(grounding.answer_variable)
    if any(isinstance(value, Variable) for value in params.values()) or answer in params:
        raise ValueError("Groundings require concrete terms and disjoint answer and input roles")
    if template is None:
        if grounding.answer_query is None:
            return None
        triples, tables, projection = parse_query(grounding.answer_query)
        if projection != [answer] or tables != ([[params]] if params else []):
            raise ValueError("Archive SELECT projection or VALUES differs from the grounding")
        if len(set(triples)) != len(triples):
            return None
        types = [triple for triple in triples if triple[1] == RDF.type and isinstance(triple[2], URIRef)]
        relations = list(set(triples) - set(types))
        return (relations, [(row, "answer_query") for row in types], [], params, answer, "answer_query")
    if (template.template_id != grounding.template_id or template.answer_variables != (answer,)
            or set(template.parameter_variables) != params.keys()):
        raise ValueError("Template identity or variable roles differ from the grounding")
    if grounding.answer_query is not None:
        triples, tables, projection = parse_query(grounding.answer_query)
        if set(triples) != set(template.triples) or tables != ([[params]] if params else []) or projection != [answer]:
            raise ValueError("Native template differs from the archived query")
    guards = list(zip(template.pattern.guards, template.guard_provenance))
    guards.extend((item.guard, item.provenance) for item in template.effective_constraints)
    return (template.pattern.triples, list(zip(template.pattern.types, template.type_provenance)),
            guards, params, answer, "native_template")


def frame(grounding, template=None):
    parts = _parts(grounding, template)
    if parts is None:
        return None
    relations, types, guards, params, answer, source = parts
    type_sources = dict(types)
    triples = _ordered(relations) + _ordered(type_sources)
    variables = {term for row in triples for term in row if isinstance(term, Variable)}
    if not {answer, *params} <= variables:
        raise ValueError("The answer and every parameter must occur in the contract")
    obligations, occurrences = [], {variable: [] for variable in variables}

    def add(kind, scope, **fields):
        identifier = f"o{len(obligations) + 1}"
        obligations.append({"id": identifier, "kind": kind, "scope": scope, **fields})
        return identifier

    add("answer", "semantic", variable=str(answer), contract_path="answer_variable")
    for variable, term in sorted(params.items()):
        add("parameter", "semantic", variable=str(variable), term=rdf_term(term),
            contract_path=f"parameters.{variable}")
    for row in triples:
        is_type = row in type_sources
        obligation = add("type" if is_type else "relation", "semantic", triple=list(map(rdf_term, row)),
                         contract_path=f"{source}.{'types' if is_type else 'relations'}",
                         provenance=type_sources[row] if is_type else source,
                         direction="subject_to_object")
        for position, term in enumerate(row):
            if isinstance(term, Variable):
                occurrences[term].append({"obligation": obligation, "position": position})
    for guard, provenance in sorted(guards, key=lambda pair: (str(pair[0].variable), pair[0].kind, pair[0].value)):
        add("guard", "rdf_representation", variable=str(guard.variable), guard=guard.kind,
            value=guard.value, provenance=provenance, contract_path=f"{source}.guards")
    for variable, incidences in sorted(occurrences.items()):
        if len(incidences) > 1:
            add("coreference", "semantic", variable=str(variable), occurrences=incidences,
                contract_path=f"{source}.shared_variable")
    return {"schema_version": VERSION, "instance_id": grounding.instance_id, "template_id": grounding.template_id,
            "graph_fingerprint": grounding.graph_fingerprint, "contract_source": source,
            "answer_variable": str(answer), "parameters": grounding.parameters,
            "existential_variables": sorted(map(str, variables - {answer, *params})),
            "existential_identity": "Independent variables may coincide unless the contract says otherwise.",
            "obligations": obligations}


def formal_description(document):
    triples = [f"{' '.join(decode_term(t).n3() for t in item['triple'])} ."
               for item in document["obligations"] if "triple" in item]
    constraints = [f"?{item['variable']} passes RDF {item['guard']}={item['value']}"
                   for item in document["obligations"] if item["kind"] == "guard"]
    bindings = [f"?{name} = {decode_term(term).n3()}" for name, term in sorted(document["parameters"].items())]
    return "\n".join([f"Project ?{document['answer_variable']} over the following conjunction:",
                      *triples, *bindings, *constraints])

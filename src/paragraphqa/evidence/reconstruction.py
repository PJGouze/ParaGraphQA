"""Historical BGP/VALUES engine from experiment 05, preserved in the package."""
from collections import Counter

from rdflib import BNode, Literal, URIRef, Variable
from rdflib.plugins.sparql import prepareQuery


class FragmentNonPrisEnCharge(ValueError):
    pass


def motifs(node, tables):
    if node.name == "BGP":
        for triple in node.triples:
            if not all(isinstance(term, (URIRef, Literal, Variable)) for term in triple):
                raise FragmentNonPrisEnCharge("Chemin SPARQL ou nœud anonyme dans le motif")
        return list(node.triples)
    if node.name == "Join":
        return motifs(node.p1, tables) + motifs(node.p2, tables)
    if node.name == "ToMultiSet" and node.p.name == "values":
        tables.append(node.p.res)
        return []
    raise FragmentNonPrisEnCharge(node.name)


def reconstruire(graph, source):
    query = prepareQuery(source)
    root = query.algebra
    if root.name != "SelectQuery" or root.datasetClause or root.p.name != "Project":
        raise FragmentNonPrisEnCharge("SELECT simple sur le graphe local requis")
    projection = root.p
    body = projection.p
    if body.name == "OrderBy":
        if not all(isinstance(condition.expr, Variable) for condition in body.expr):
            raise FragmentNonPrisEnCharge("ORDER BY sur variables uniquement")
        body = body.p
    tables = []
    triples = motifs(body, tables)
    if not triples:
        raise FragmentNonPrisEnCharge("Motif de triplets vide")

    visible = list(projection.PV)
    counts = Counter(term for triple in triples for term in triple if isinstance(term, Variable))
    # L’élargissement de projection préserve les solutions du fragment sans DISTINCT ni LIMIT.
    expanded = list(dict.fromkeys([*visible, *sorted(counts)]))
    original = graph.query(query)
    expected = Counter(tuple(row) for row in original)
    projection["PV"] = root["PV"] = expanded
    solutions = []
    observed = Counter()
    for row in graph.query(query):
        binding = dict(zip(expanded, row))
        observed[tuple(binding[var] for var in visible)] += 1
        proof = tuple(dict.fromkeys(
            tuple(binding[term] if isinstance(term, Variable) else term for term in triple)
            for triple in triples
        ))
        if any(None in triple or triple not in graph for triple in proof):
            raise ValueError("Un triplet instancié est absent du graphe")
        solutions.append((binding, proof))
    if expected != observed:
        raise ValueError("La projection élargie a modifié les solutions visibles")
    return {
        "projection": visible,
        "motifs": triples,
        "constantes": sorted({term for triple in triples for term in triple if not isinstance(term, Variable)}, key=lambda term: term.n3()),
        "variables_partagees": sorted(var for var, count in counts.items() if count > 1),
        "values": tables,
        "solutions": solutions,
    }


def terme(term):
    if term is None:
        return None
    if isinstance(term, Literal):
        return {
            "type": "literal", "value": str(term),
            **({"xml:lang": term.language} if term.language else {}),
            **({"datatype": str(term.datatype)} if term.datatype else {}),
        }
    kind = "bnode" if isinstance(term, BNode) else "variable" if isinstance(term, Variable) else "uri"
    return {"type": kind, "value": str(term)}


def encodage(result):
    return {
        "projection": [str(var) for var in result["projection"]],
        "motifs": [[terme(term) for term in triple] for triple in result["motifs"]],
        "constantes": [terme(term) for term in result["constantes"]],
        "variables_partagees": [str(var) for var in result["variables_partagees"]],
        "values": [
            [{str(var): None if term == "UNDEF" else terme(term) for var, term in row.items()}
             for row in table]
            for table in result["values"]
        ],
        "solutions": [
            {"liaisons": {str(var): terme(term) for var, term in binding.items()},
             "preuve": [[terme(term) for term in triple] for triple in proof]}
            for binding, proof in result["solutions"]
        ],
    }

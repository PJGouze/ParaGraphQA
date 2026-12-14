"""Conservative English realization of directed rooted trees."""

from collections import defaultdict, deque
import re

from rdflib import Literal, RDF, URIRef, Variable

from ..patterns.model import decode_term


class Unsupported(ValueError):
    pass


def article(noun):
    return ("an " if noun[0].lower() in "aeiou" else "a ") + noun


def noun_phrase(label):
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9 -]*(?:'[A-Za-z]+)?", label):
        raise Unsupported(f"Label is outside the noun-phrase grammar: {label}")
    return label.lower() if " " not in label and not label.isupper() else label


def clause(property_label, outgoing, child):
    """Direction-sensitive noun-role constructions, including explicit 'has'/'of'."""
    name = noun_phrase(property_label)
    if name.startswith("has "):
        name = noun_phrase(name[4:])
    elif name.endswith(" of"):
        name = noun_phrase(name[:-3])
        return f"is {article(name)} of {child}" if outgoing else f"has {child} as {article(name)}"
    elif name.split()[0] in {"is", "are", "was", "were", "can", "will", "does", "do"}:
        raise Unsupported(f"No supported relation frame for {property_label}")
    return f"has {child} as {article(name)}" if outgoing else f"is {article(name)} of {child}"


def resolve(document, lexicon):
    trace = []
    labels = {}
    params = {Variable(key): decode_term(value) for key, value in document["parameters"].items()}

    def get(term, role, obligation):
        term = params.get(term, term)
        if isinstance(term, Variable):
            return
        label = labels.get((term, role))
        if label is None:
            label = labels[term, role] = lexicon.resolve(term, role)
        trace.append({"obligation": obligation, "role": role, "rdf_term": term.n3(), **label.document()})

    for item in document["obligations"]:
        if "triple" in item:
            s, p, o = map(decode_term, item["triple"])
            get(s, "entity", item["id"])
            if item["kind"] == "type":
                get(o, "class", item["id"])
            else:
                get(p, "predicate", item["id"])
                get(o, "entity", item["id"])
        elif item["kind"] == "parameter":
            get(Variable(item["variable"]), "entity", item["id"])
    return labels, trace


def realize(document, labels):
    root = Variable(document["answer_variable"])
    params = {Variable(key): decode_term(value) for key, value in document["parameters"].items()}
    links, types = defaultdict(list), defaultdict(list)
    rendered = {}
    vertices = {root}
    for item in document["obligations"]:
        kind = item["kind"]
        if kind == "guard":
            raise Unsupported("RDF guard has no verified English realization")
        if "triple" not in item:
            continue
        s, p, o = map(decode_term, item["triple"])
        identifier = item["id"]
        vertices.add(s)
        if kind == "type":
            types[s].append((identifier, noun_phrase(labels[o, "class"].text)))
            continue
        if p == RDF.type or not isinstance(p, URIRef):
            raise Unsupported("Dynamic class or predicate")
        links[s].append((o, p, True, identifier))
        links[o].append((s, p, False, identifier))
        vertices.add(o)
    # Build a rooted spanning tree. A non-tree edge can repeat a fixed,
    # unambiguous named referent without giving a generated name to a variable.
    tree = defaultdict(list)
    discovered, inspected = {root}, set()
    queue = deque([root])
    repeated = defaultdict(list)
    while queue:
        parent = queue.popleft()
        for child, predicate, outgoing, identifier in links[parent]:
            if identifier in inspected:
                continue
            inspected.add(identifier)
            if child not in discovered:
                discovered.add(child)
                queue.append(child)
                tree[parent].append((child, predicate, outgoing, identifier))
                continue
            if isinstance(params.get(child, child), URIRef):
                anchor, attachment, direction = child, parent, outgoing
            elif isinstance(params.get(parent, parent), URIRef):
                anchor, attachment, direction = parent, child, not outgoing
            else:
                raise Unsupported("Cycle or parallel arc requires repeating an unnamed variable")
            repeated[attachment].append((anchor, predicate, direction, identifier))
    if discovered != vertices:
        raise Unsupported("Disconnected contract")
    visited = set()
    mentions = {}

    def walk(node):
        if node in visited:
            raise Unsupported("Graph revisits a node outside a rooted tree")
        visited.add(node)
        classes = types[node]
        primary = classes[0][1] if classes else None
        term = params.get(node, node)
        parts = []
        rest = classes if isinstance(term, Literal) else classes[1:]
        for identifier, name in rest:
            parts.append(f"is {article(name)}")
            rendered[identifier] = parts[-1]
        for child, predicate, outgoing, identifier in tree[node]:
            text = clause(labels[predicate, "predicate"].text, outgoing, walk(child))
            parts.append(text)
            rendered[identifier] = text
        for anchor, predicate, outgoing, identifier in repeated[node]:
            anchored = params.get(anchor, anchor)
            label = labels[anchored, "entity"].text
            text = clause(labels[predicate, "predicate"].text, outgoing, f"the entity “{label}”")
            parts.append(text)
            rendered[identifier] = text
        if isinstance(term, Literal):
            if parts:
                raise Unsupported("A constrained literal needs an explicit lexical realization")
            text = labels[term, "entity"].text
        elif node == root:
            text = "Which " + primary if primary else "What"
        elif isinstance(term, Variable):
            text = article(primary) if primary else "something"
        else:
            text = labels[term, "entity"].text
            if primary or parts:
                text = f"the {primary or 'entity'} “{text}”"
        if primary and not isinstance(term, Literal):
            rendered[classes[0][0]] = text
        if parts:
            # Restrictive relative clauses share the same noun phrase and bind all branches.
            glue = " " if node == root else " that "
            coordination = " and ".join(parts)
            if len(parts) == 2:
                first, second = (part.split(" ", 1) for part in parts)
                if first[0] == second[0]:
                    coordination = f"{first[0]} both {first[1]} and {second[1]}"
                else:
                    coordination = "both " + coordination
            elif len(parts) > 2:
                coordination = ", ".join(parts[:-1]) + ", and " + parts[-1]
            text += glue + coordination
        mentions[node] = text
        return text

    question = walk(root)
    if visited != vertices:
        raise Unsupported("Disconnected contract")
    for item in document["obligations"]:
        kind = item["kind"]
        if kind in {"answer", "parameter", "coreference"}:
            rendered[item["id"]] = mentions[Variable(item["variable"])]
    return question + "?", rendered

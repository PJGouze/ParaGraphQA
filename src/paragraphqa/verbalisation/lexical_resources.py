"""Answer-blind lexical overlays and configurable RDF annotation routing."""
from collections import defaultdict
from dataclasses import dataclass, replace
from functools import cached_property
from hashlib import sha256
import re
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import DCTERMS, RDFS, SKOS

from .lexicon import ALIASES, PRIMARY, Label, Lexicon, _english, key

DESCRIPTIONS = (SKOS.definition, DCTERMS.description, RDFS.comment,
                URIRef("http://schema.org/description"), URIRef("https://schema.org/description"))
ROLES = ("entity", "predicate", "class")


@dataclass(frozen=True)
class PrefixRoute:
    role: str
    term_prefix: str
    annotation_prefix: str
    suffix_pattern: str

    def subject(self, term, role):
        suffix = str(term).removeprefix(self.term_prefix)
        if role == self.role and str(term).startswith(self.term_prefix) and re.fullmatch(self.suffix_pattern, suffix):
            return URIRef(self.annotation_prefix + suffix)
        return None


@dataclass(frozen=True)
class LexicalResource:
    identifier: str
    graph: Graph
    routes: tuple[PrefixRoute, ...] = ()
    label_properties: tuple = PRIMARY + ALIASES
    description_properties: tuple = DESCRIPTIONS
    identifier_paths: tuple = ()


@dataclass(frozen=True)
class DictionaryEntry:
    term: URIRef
    role: str
    text: str
    source: str
    language: str | None = None


class LayeredLexicon(Lexicon):
    """Use lexical RDF and dictionary entries without adding them to the KG."""

    def __init__(self, graph, *, resources=(), dictionary=()):
        super().__init__(graph)
        annotations = LexicalResource("snapshot-annotations", graph, label_properties=(),
                                      identifier_paths=((DCTERMS.identifier,),))
        self.resources = (annotations, *resources)
        self.dictionary = defaultdict(list)
        for entry in dictionary:
            if (not isinstance(entry.term, URIRef) or entry.role not in ROLES or not entry.source
                    or not _english(Literal(entry.text, lang=entry.language)) or not key(entry.text)):
                raise ValueError("Invalid English lexical dictionary entry")
            self.dictionary[entry.term, entry.role].append(entry)
            self._role_terms[entry.role].add(entry.term if entry.role == "entity" else str(entry.term))
        self._raw_cache = {}
        self._resolved_cache = {}

    def _annotation_options(self, term, role):
        options = []
        for priority, resource in enumerate(self.resources):
            subjects = [term, *(mapped for route in resource.routes if (mapped := route.subject(term, role)))]
            for subject in subjects:
                for kind, properties in (("explicit", resource.label_properties),
                                         ("derived_description", resource.description_properties)):
                    for rank, predicate in enumerate(properties):
                        for label in resource.graph.objects(subject, predicate):
                            if not _english(label) or not key(str(label)) or str(label) == str(term):
                                continue
                            text = " ".join(str(label).split())
                            category = ("derived_mapping" if kind == "explicit" and subject != term else kind)
                            language = (label.language or "").lower()
                            options.append(((kind != "explicit", priority, rank, language != "en", not language,
                                             key(text), text, language, str(label), str(subject)),
                                            Label(text, category, str(predicate), label.language, provenance={
                                                "kind": category, "resource": resource.identifier, "subject": str(subject),
                                                "term": str(term), "predicate": str(predicate), "value": str(label),
                                            })))
        return options

    def _identifiers(self, term):
        for resource in self.resources:
            for path in resource.identifier_paths:
                nodes = [term]
                for predicate in path:
                    nodes = [value for node in nodes for value in resource.graph.objects(node, predicate)]
                for value in sorted({str(n) for n in nodes if isinstance(n, Literal) and key(str(n))}):
                    yield value, {"resource": resource.identifier, "subject": str(term),
                                  "path": list(map(str, path)), "value": value}

    def _raw(self, term, role):
        cache_key = term, role
        if cache_key in self._raw_cache:
            return self._raw_cache[cache_key]
        base = super().resolve(term, role)
        entry = min(self.dictionary[cache_key], key=lambda x: (x.source, key(x.text), x.text, x.language or ""),
                    default=None)
        if entry:
            result = Label(" ".join(entry.text.split()), "explicit_dictionary", language=entry.language,
                           provenance={"kind": "explicit", "resource": entry.source, "subject": str(term),
                                       "value": entry.text})
        elif base.source == "explicit_label":
            equivalent = [literal for source, predicate, literal, text in self.labels[term]
                          if source == base.source and str(predicate) == base.annotation and text == base.text]
            annotation = min(equivalent, key=lambda value: (
                value.language != "en", value.language is None, value.language or "", str(value)))
            result = replace(base, language=annotation.language,
                             provenance={"kind": "explicit", "resource": "snapshot",
                                         "subject": str(term), "predicate": base.annotation,
                                         "value": str(annotation)})
        else:
            candidates = self._annotation_options(term, role)
            if candidates:
                result = min(candidates, key=lambda x: x[0])[1]
            elif role == "entity" and base.source == "formal_fallback" and (identifier := next(self._identifiers(term), None)):
                value, trace = identifier
                result = Label("identifier " + value, "derived_identifier",
                               provenance={"kind": "derived_identifier", **trace})
            else:
                result = replace(base, provenance={"kind": "derived_local_name" if base.source == "iri_local_name"
                                                    else "unresolved", "resource": "snapshot_iri",
                                                    "subject": str(term)})
        self._raw_cache[cache_key] = result
        return result

    @cached_property
    def _role_terms(self):
        return {"entity": self.entity_iris, "predicate": self.predicate_iris, "class": self.class_iris}

    @cached_property
    def _surfaces(self):
        result = {role: defaultdict(set) for role in ROLES}
        for role, terms in self._role_terms.items():
            for value in sorted(terms, key=str):
                term = URIRef(value)
                label = self._raw(term, role)
                if label.source != "formal_fallback":
                    result[role][key(label.text)].add(str(term))
        return result

    def resolve(self, term, role):
        if not isinstance(term, URIRef):
            label = super().resolve(term, role)
            return replace(label, provenance={
                "kind": "rdf_literal" if isinstance(term, Literal) else "unresolved",
                "resource": "snapshot_term", "value": term.n3(),
            })
        cache_key = term, role
        if cache_key in self._resolved_cache:
            return self._resolved_cache[cache_key]
        base = self._raw(term, role)
        peers = self._surfaces[role].get(key(base.text), set()) - {str(term)}
        # Keep a canonical alias only when it is injective within the public role index.
        if peers and base.source != "formal_fallback":
            identifier = next(self._identifiers(term), None) if role == "entity" else None
            if identifier and any(any(value == identifier[0] for value, _ in self._identifiers(URIRef(peer)))
                                  for peer in peers):
                identifier = None
            value, provenance = identifier or ("ref " + sha256(str(term).encode()).hexdigest()[:16], None)
            label = f"{base.text} ({value})"
            if self._surfaces[role].get(key(label), set()) - {str(term)}:
                label = f"{base.text} (ref {sha256(str(term).encode()).hexdigest()[:16]})"
                provenance = None
            matches = self._surfaces[role].get(key(label), set()) - {str(term)}
            if matches:
                base = replace(base, ambiguous_with=tuple(sorted(peers)))
            else:
                base = replace(base, text=label, source="disambiguated_alias", ambiguous_with=(),
                               provenance={"kind": "disambiguated_alias", "base": base.provenance,
                                           "unqualified": base.text, "identifier": provenance})
        self._resolved_cache[cache_key] = base
        return base

    def unqualified_label(self, term, role):
        label = self.resolve(term, role)
        return label.provenance.get("unqualified") if label.source == "disambiguated_alias" else None

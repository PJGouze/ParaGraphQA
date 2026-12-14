"""Explicit question roles over a local RDF motif."""
from copy import deepcopy
from dataclasses import dataclass, field
import re

from rdflib import Literal, RDF, URIRef, Variable

from ..patterns.model import Guard, Pattern, decode_term, rdf_term

VERSION = "0.1.0"
MULTIVARIABLE_VERSION = "0.2.0"
VAR = re.compile(r"[A-Za-z_][A-Za-z_0-9]*\Z")
IRI = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:[^<>\x00-\x20\"{}|^\x60\\]*\Z")


def portable_iri(value):
    return isinstance(value, str) and IRI.fullmatch(value) is not None


def check_term(term):
    if isinstance(term, Variable) and VAR.fullmatch(str(term)):
        return
    if isinstance(term, URIRef) and portable_iri(term):
        return
    if isinstance(term, Literal) and (term.datatype is None or portable_iri(term.datatype)):
        if term.language is None or re.fullmatch(r"[A-Za-z]+(?:-[A-Za-z0-9]+)*", term.language):
            return
    raise ValueError(f"Invalid v0.1 template RDF term: {term!r}")


def guard_key(guard):
    return (guard.variable, guard.kind, guard.value.lower() if guard.kind == "language" else guard.value)


@dataclass(frozen=True)
class Constraint:
    """A supported internal unary guard with explicit provenance."""
    guard: Guard
    provenance: str

    def __post_init__(self):
        if not isinstance(self.guard, Guard):
            raise ValueError("A v0.1 additional constraint must be an RDF guard")
        if not isinstance(self.provenance, str) or not self.provenance.strip():
            raise ValueError("A constraint requires provenance")
        if self.guard.kind == "datatype" and not portable_iri(self.guard.value):
            raise ValueError("A datatype guard requires an absolute IRI")
        if self.guard.kind == "language" and not re.fullmatch(r"[A-Za-z]+(?:-[A-Za-z0-9]+)*", self.guard.value):
            raise ValueError("Invalid language tag")


@dataclass(frozen=True)
class Template:
    pattern: Pattern
    answer_variables: tuple[Variable, ...]
    parameter_variables: tuple[Variable, ...] = ()
    existential_variables: tuple[Variable, ...] = ()
    effective_constraints: tuple[Constraint, ...] = ()
    type_provenance: tuple[str, ...] = ()
    guard_provenance: tuple[str, ...] = ()
    lexical_annotations: dict = field(default_factory=dict, compare=False)
    provenance: dict = field(default_factory=dict, compare=False)

    def __post_init__(self):
        # Snapshot the formal inputs, even if callers supplied lists.
        pattern = self.pattern
        if not isinstance(pattern, Pattern):
            raise ValueError("Expected a Pattern")
        pattern = Pattern(tuple(map(tuple, pattern.triples)), tuple(map(tuple, pattern.types)),
                          tuple(pattern.guards), pattern.root)
        object.__setattr__(self, "pattern", pattern)
        for name in ("answer_variables", "parameter_variables", "existential_variables",
                     "effective_constraints", "type_provenance", "guard_provenance"):
            object.__setattr__(self, name, tuple(getattr(self, name)))
        for name in ("lexical_annotations", "provenance"):
            value = getattr(self, name)
            if not isinstance(value, dict):
                raise ValueError(f"{name} must be an object")
            object.__setattr__(self, name, deepcopy(value))

        declared = self.answer_variables + self.parameter_variables + self.existential_variables
        for triple in self.triples:
            for term in triple:
                check_term(term)
        if any(p == RDF.type and isinstance(o, URIRef) for _, p, o in pattern.triples):
            raise ValueError("Place explicit class restrictions in pattern.types with provenance")
        variables = {term for row in self.triples for term in row if isinstance(term, Variable)}
        if not self.answer_variables or any(not isinstance(v, Variable) for v in declared):
            raise ValueError("At least one answer variable and RDF variables for all roles are required")
        if len(set(declared)) != len(declared) or set(declared) != variables:
            raise ValueError("Answer, parameter and existential variables must partition the motif")
        if len(set(self.triples)) != len(self.triples):
            raise ValueError("An RDF triple may occur only once across relations and types")
        if len(pattern.types) != len(self.type_provenance) or any(
                not isinstance(p, str) or not p.strip() for p in self.type_provenance):
            raise ValueError("Each selected type requires provenance")
        if len(pattern.guards) != len(self.guard_provenance):
            raise ValueError("Each pattern guard requires provenance")
        for guard, source in zip(pattern.guards, self.guard_provenance):
            Constraint(guard, source)
        if any(not isinstance(item, Constraint) for item in self.effective_constraints):
            raise ValueError("Unsupported additional constraint")
        if any(g.variable not in variables for g in self.guards):
            raise ValueError("Constraint targets an undeclared variable")
        if len(set(map(guard_key, self.guards))) != len(self.guards):
            raise ValueError("Duplicate effective guard")

        if self.multivariable:
            from .canonicalization import _canonical

            _, names = _canonical(self)
            object.__setattr__(self, "answer_variables", tuple(sorted(self.answer_variables, key=names.__getitem__)))

    @property
    def multivariable(self):
        return len(self.answer_variables) > 1

    @property
    def schema_version(self):
        return MULTIVARIABLE_VERSION if self.multivariable else VERSION

    @property
    def triples(self):
        return self.pattern.triples + self.pattern.types

    @property
    def guards(self):
        return self.pattern.guards + tuple(item.guard for item in self.effective_constraints)

    @property
    def template_id(self):
        from .canonicalization import template_identity

        return template_identity(self)

    def to_document(self):
        from .validation import validate_template

        def rows(triples):
            return [[rdf_term(term) for term in triple] for triple in triples]

        def guard(item, source):
            return {"variable": str(item.variable), "kind": item.kind,
                    "value": item.value, "provenance": source}

        validation = validate_template(self)
        identifiers = self.pattern.ids(lexical_tiebreak=True)
        return {
            "schema_version": self.schema_version,
            **(self.pattern.topology_ids() if self.multivariable else {}),
            "template_id": self.template_id,
            "structural_pattern_id": identifiers["structural_pattern_id"],
            "semantic_pattern_id": identifiers["semantic_pattern_id"],
            "pattern": {
                "triples": rows(self.pattern.triples),
                "types": [{"triple": row, "provenance": source}
                          for row, source in zip(rows(self.pattern.types), self.type_provenance)],
                "guards": [guard(item, source) for item, source in zip(self.pattern.guards, self.guard_provenance)],
                "root": None if self.pattern.root is None else str(self.pattern.root),
            },
            "answer_variables": list(map(str, self.answer_variables)),
            "parameter_variables": list(map(str, self.parameter_variables)),
            "existential_variables": list(map(str, self.existential_variables)),
            "effective_constraints": [guard(item.guard, item.provenance) for item in self.effective_constraints],
            "lexical_annotations": deepcopy(self.lexical_annotations),
            "provenance": deepcopy(self.provenance),
            "validation_status": validation,
            "compilation_status": validation["compilation"],
            "compatibility": {
                "scope": "parameterized" if self.parameter_variables else "global",
                "internal_validation": "bgp-and-rdf-guards",
                "historical_proof": validation["compilation"] == "supported",
            },
        }

    @classmethod
    def from_document(cls, document):
        def variables(names):
            return tuple(Variable(name) for name in names)

        def guard(row):
            return Guard(Variable(row["variable"]), row["kind"], row["value"])

        def triples(rows):
            return tuple(tuple(map(decode_term, row)) for row in rows)

        try:
            if document["schema_version"] not in (VERSION, MULTIVARIABLE_VERSION):
                raise ValueError("Unsupported template schema version")
            motif = document["pattern"]
            template = cls(
                Pattern(triples(motif["triples"]), triples(row["triple"] for row in motif["types"]),
                        tuple(map(guard, motif["guards"])),
                        Variable(motif["root"]) if motif["root"] is not None else None),
                variables(document["answer_variables"]), variables(document["parameter_variables"]),
                variables(document["existential_variables"]),
                tuple(Constraint(guard(row), row["provenance"]) for row in document["effective_constraints"]),
                tuple(row["provenance"] for row in motif["types"]),
                tuple(row["provenance"] for row in motif["guards"]),
                document["lexical_annotations"], document["provenance"],
            )
            # Canonical JSON envelope check also detects dropped term data and forged statuses.
            expected = template.to_document()
            if template.multivariable and document.get("topology_identity_version") == "1":
                # Historical topology digests are opaque. The contract, family and
                # all other fields still have to match the reconstructed template.
                for field, prefix in (("directed_topology_id", "dtop"), ("undirected_topology_id", "utop")):
                    value = document.get(field)
                    if not isinstance(value, str) or not re.fullmatch(rf"{prefix}-v1-[0-9a-f]{{24}}", value):
                        raise ValueError("Malformed historical topology identifier")
                    expected[field] = value
                expected["topology_identity_version"] = "1"
            if document != expected or type(document["compatibility"]["historical_proof"]) is not bool:
                raise ValueError("Inconsistent template document")
            return template
        except (AttributeError, KeyError, TypeError) as exc:
            raise ValueError("Malformed template document") from exc

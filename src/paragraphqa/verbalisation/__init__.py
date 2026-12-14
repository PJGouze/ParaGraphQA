"""Deterministic, answer-blind canonical English KGQA verbalisation."""

from pyparsing import ParseBaseException

from ..evidence.reconstruction import FragmentNonPrisEnCharge
from .contract import Grounding, VERSION, formal_description, frame
from .lexicon import Lexicon
from .realisation import Unsupported, realize, resolve


def verbalise(grounding, lexicon, *, template=None):
    """Return separate semantic frame, lexical decisions and natural or formal renderings."""
    if not isinstance(grounding, Grounding):
        raise TypeError("Pass an answer-blind Grounding")
    output = {"schema_version": VERSION, "instance_id": grounding.instance_id,
              "template_id": grounding.template_id, "graph_fingerprint": grounding.graph_fingerprint,
              "question": None, "formal_description": None, "frame": None, "lexical_trace": [],
              "realisation": {}, "linguistic_validation": "not_evaluated"}
    if len(grounding.answer_variables) > 1 or template is not None and template.multivariable:
        return {**output, "status": "unsupported", "reason": "Canonical verbalisation requires one answer column"}
    try:
        document = frame(grounding, template)
        if document is None:
            return {**output, "status": "unsupported", "reason": "No recoverable portable contract or native template"}
        output["frame"] = document
        labels, output["lexical_trace"] = resolve(document, lexicon)
        output["formal_description"] = formal_description(document)
        if any(label.ambiguous_with for label in labels.values()):
            return {**output, "status": "ambiguous", "reason": "A selected label denotes multiple RDF IRIs"}
        if any(label.source == "formal_fallback" for label in labels.values()):
            return {**output, "status": "insufficient_lexicalisation", "reason": "A required term has no supported English label"}
        question, realized = realize(document, labels)
        if set(realized) != {item["id"] for item in document["obligations"]}:
            raise ValueError("Surface realization omitted a formal obligation")
        return {**output, "status": "generated", "reason": None, "question": question, "realisation": realized}
    except (Unsupported, FragmentNonPrisEnCharge) as error:
        return {**output, "status": "unsupported", "reason": str(error)}
    except (ValueError, TypeError, KeyError, ParseBaseException) as error:
        return {**output, "status": "error", "reason": str(error)}


__all__ = ["Grounding", "Lexicon", "verbalise"]

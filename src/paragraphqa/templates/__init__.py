"""Formal question template API, independent of language generation."""
from .canonicalization import semantic_obligations, template_identity
from .compilation import CompiledTemplate, UnsupportedCompilation, compile_template, parameter_status, reconstruct_template
from .model import Constraint, Template
from .validation import check_witness, find_witness, validate_template

__all__ = [
    "CompiledTemplate", "Constraint", "Template", "UnsupportedCompilation",
    "check_witness", "compile_template", "find_witness", "parameter_status",
    "reconstruct_template", "semantic_obligations", "template_identity", "validate_template",
]

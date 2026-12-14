"""ParaGraphQA public API for local, evidence-backed RDF pattern discovery."""

__version__ = "0.1.9"

from .catalogue import Catalogue, export_dot, graph_view, proof_view
from .configuration import ExtractionConfig, ValidationBudget
from .evidence import pattern_query, reconstruct_proofs, verify_sparql
from .ingestion import KnowledgeGraph, load_kg
from .patterns.extraction import extract_patterns
from .patterns.model import Guard, Pattern
from .validation import recompute_support, validate_witness

__all__ = [
    "Catalogue", "ExtractionConfig", "Guard", "KnowledgeGraph", "Pattern", "ValidationBudget",
    "export_dot", "extract_patterns", "graph_view", "load_kg", "pattern_query", "proof_view",
    "recompute_support", "reconstruct_proofs", "validate_witness", "verify_sparql",
]

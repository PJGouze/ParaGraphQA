"""Extraction profiles and independent, progressive validation budgets."""
from dataclasses import dataclass, replace


def positive_integer(value, name):
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer")


def positive_seconds(value, name):
    from math import isfinite
    if value is not None and (isinstance(value, bool) or not isinstance(value, (float, int))
                              or not isfinite(value) or value <= 0):
        raise ValueError(f"{name} must be positive, finite or null")


@dataclass(frozen=True)
class ValidationBudget:
    bindings: int = 2500
    states: int = 16000
    seconds: float | None = None

    def __post_init__(self):
        positive_integer(self.bindings, "bindings")
        positive_integer(self.states, "states")
        positive_seconds(self.seconds, "seconds")


@dataclass(frozen=True)
class ExtractionConfig:
    max_arcs: int = 5
    max_variables: int = 6
    min_support: int = 1
    max_degree: int = 48
    max_centers: int = 5000
    per_signature_width: int = 420
    per_star_width: int = 900
    per_composition_family: int = 180
    cycle_multiplier: int = 3
    star_width: int = 4
    composition: bool = True
    characteristic_sets: bool = True
    include_classic: bool = True
    discovery_operations: int = 180000
    discovery_seconds: float | None = None
    seed: int = 0
    priority: str = "rare_first"
    validation: ValidationBudget = ValidationBudget()

    def __post_init__(self):
        for name in ("max_arcs", "max_variables", "min_support", "max_degree", "max_centers",
                     "per_signature_width", "per_star_width", "per_composition_family",
                     "cycle_multiplier", "star_width", "discovery_operations"):
            positive_integer(getattr(self, name), name)
        if self.max_variables > 8:
            raise ValueError("Exact canonicalization supports at most eight variables")
        positive_seconds(self.discovery_seconds, "discovery_seconds")
        if type(self.seed) is not int or self.priority != "rare_first":
            raise ValueError("Expected integer seed and rare_first priority")
        if any(type(getattr(self, name)) is not bool for name in ("composition", "characteristic_sets", "include_classic")):
            raise ValueError("Discovery switches must be booleans")
        if not (self.composition or self.characteristic_sets):
            raise ValueError("Enable at least one discovery method")
        if not isinstance(self.validation, ValidationBudget):
            raise TypeError("validation must be a ValidationBudget")

    @classmethod
    def profile(cls, name):
        config = cls()
        if name == "deterministic":
            return config
        if name == "09b":
            return replace(config, composition=False, max_arcs=4, max_variables=5)
        if name == "09c":
            return replace(config, discovery_seconds=10, validation=ValidationBudget(seconds=0.045))
        raise ValueError(f"Unknown extraction profile: {name}")

    @classmethod
    def from_dict(cls, data):
        options = dict(data)
        if "validation" in options:
            options["validation"] = ValidationBudget(**options["validation"])
        return cls(**options)

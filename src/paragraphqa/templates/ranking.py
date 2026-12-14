"""Transparent structural preferences over sampled RDF observations."""
from fractions import Fraction

DEFAULT_WEIGHTS = {"portable_parameters": 3, "lexical_parameters": 3, "portable_answer": 2,
                   "parameter_economy": 1, "terminal_answer": 1}


def preference(profiles, answer, parameters, weights):
    def average(field, variables):
        values = [profiles[v][field] for v in variables if profiles[v][field] is not None]
        return Fraction(sum(values), len(values)) if values else None

    values = {
        "portable_parameters": average("portable_observed", parameters),
        "lexical_parameters": average("lexical_observed", parameters),
        "portable_answer": average("portable_observed", (answer,)),
        "parameter_economy": Fraction(1, 1 + len(parameters)),
        "terminal_answer": Fraction(profiles[answer]["position"] == "terminal"),
    }
    # Missing observations do not contribute to either side of the weighted mean.
    available_weight = sum(weights[k] for k, value in values.items() if value is not None)
    score = (sum(weights[k] * value for k, value in values.items() if value is not None) / available_weight
             if available_weight else None)
    return {
        "score": float(score) if score is not None else None,
        "components": {k: {"value": float(v) if v is not None else None, "weight": weights[k]}
                       for k, v in values.items()},
        "missing": [k for k, v in values.items() if v is None],
        "observed_denominators": {
            name: sum(profiles[v][field] is not None for v in parameters)
            for name, field in (("portable_parameters", "portable_observed"),
                                ("lexical_parameters", "lexical_observed"))
        } | {"total_parameters": len(parameters)},
    }

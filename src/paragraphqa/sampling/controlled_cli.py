"""Shared configuration adapter for profiling and verified composition."""
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..configuration import ValidationBudget
from ..templates.instance_model import json_bytes
from ..templates.instantiation import InstantiationConfig
from ..templates.negatives import NegativePolicy
from ..templates.reference import ReferenceBudget
from .capacity_profiles import ProfileConfig, profile_catalogue


def profile_job(kg, templates, identifiers, job, *, measure=False):
    allowed = {"profile", "discovery", "reference", "negative_policy"}
    if set(job) - allowed:
        raise ValueError("Unrecognized profile configuration fields")
    discovery = dict(job.get("discovery", {}))
    for key in ("discovery", "evidence"):
        if key in discovery:
            discovery[key] = ValidationBudget(**discovery[key])
    return profile_catalogue(kg, templates, identifiers, ProfileConfig(**job.get("profile", {})),
                             InstantiationConfig(**discovery), ReferenceBudget.from_dict(job.get("reference", {})),
                             negative_policy=(NegativePolicy(**job["negative_policy"])
                                              if job.get("negative_policy") is not None else None),
                             measure=measure)


def read(path):
    return json.loads(path.read_bytes())


def export(output, result, inputs):
    if output.resolve() in {path.resolve() for path in inputs}:
        raise ValueError("Use a separate output path")
    with NamedTemporaryFile(dir=output.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(json_bytes(result))
            handle.close()
            temporary.replace(output)
        finally:
            temporary.unlink(missing_ok=True)

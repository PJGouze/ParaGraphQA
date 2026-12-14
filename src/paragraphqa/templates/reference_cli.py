"""Local JSON adapter for a reference or a finite negative-generation job."""
from dataclasses import asdict
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from rdflib import Variable

from ..ingestion import load_kg
from ..patterns.model import decode_term
from .instance_model import json_bytes
from .model import Template
from .negatives import NegativePolicy, generate_negatives
from .reference import ReferenceBudget, instantiate_reference


def run(graph, template_file, job_file, output, *, negative, measure, canonicalization="legacy"):
    if output.resolve() in {path.resolve() for path in (graph, template_file, job_file)}:
        raise ValueError("Use a separate output path")
    kg = load_kg(graph, canonicalization=canonicalization)
    template = Template.from_document(json.loads(template_file.read_bytes()))
    job = json.loads(job_file.read_bytes())
    budget = ReferenceBudget.from_dict(job.pop("budget", {}))

    def binding(row):
        return {Variable(variable): decode_term(value) for variable, value in row.items()}

    if negative:
        parents = [binding(row) for row in job.pop("parents")]
        universe = job.pop("universe", None)
        if universe is not None:
            universe = {Variable(variable): tuple(map(decode_term, values)) for variable, values in universe.items()}
        result = generate_negatives(kg, template, parents, NegativePolicy(**job.pop("policy", {})),
                                    budget, universe=universe, measure=measure)
    else:
        result = instantiate_reference(kg, template, binding(job.pop("parameters", {})), budget, measure=measure)
    if job:
        raise ValueError("Unrecognized job fields: " + ", ".join(sorted(job)))
    result["budget"] = asdict(budget)
    with NamedTemporaryFile(dir=output.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(json_bytes(result))
            stream.close()
            temporary.replace(output)
        finally:
            temporary.unlink(missing_ok=True)

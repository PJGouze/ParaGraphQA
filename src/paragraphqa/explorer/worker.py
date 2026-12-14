"""Bounded, cancellable work outside the Streamlit process."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Timer

from paragraphqa import (Catalogue, ExtractionConfig, ValidationBudget, extract_patterns,
                            load_kg, recompute_support, reconstruct_proofs)
from paragraphqa.patterns.model import rdf_term


class Job:
    def __init__(self, request, wall_seconds):
        self.directory = tempfile.TemporaryDirectory(prefix="kgrag-job-")
        self.path = Path(self.directory.name)
        self.action = request["action"]
        self.timed_out = False
        (self.path / "request.json").write_text(json.dumps(request))
        with (self.path / "worker.log").open("w") as log:
            self.process = subprocess.Popen([sys.executable, "-m", __name__, str(self.path)],
                                            stdout=log, stderr=log)
        self.timer = Timer(wall_seconds, self._deadline)
        self.timer.daemon = True
        self.timer.start()

    def _deadline(self):
        if self.process.poll() is None:
            self.timed_out = True
            self.process.kill()
            self.process.wait()

    def stop(self):
        self.timer.cancel()
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait(timeout=2)
        self.directory.cleanup()

    def poll(self):
        if self.timed_out:
            self.stop()
            return "timeout", None
        if self.process.poll() is None:
            step = self.path / "stage"
            return "running", step.read_text() if step.exists() else "Starting worker"
        try:
            payload = json.loads((self.path / "result.json").read_text())
            if "error" in payload:
                return "error", payload["error"]
            if self.action == "extract":
                return "done", Catalogue.load(self.path / "catalogue.json.gz")
            return "done", payload
        except (OSError, ValueError):
            return "error", "Worker exited without a usable result"
        finally:
            self.timer.cancel()
            self.directory.cleanup()


def run(directory):
    request = json.loads((directory / "request.json").read_text())

    def stage(message):
        temp = directory / "stage.tmp"
        temp.write_text(message)
        temp.replace(directory / "stage")

    try:
        stage("Loading and verifying the RDF snapshot")
        kg = load_kg(request["source"], format=request.get("format"), ontology=request.get("ontology"))
        if kg.metadata["graph_sha256"] != request["graph_sha256"]:
            raise ValueError("The graph changed on disk. Reload it first.")
        profile = kg.ontology.metadata["graph_sha256"] if kg.ontology else None
        if profile != request.get("ontology_sha256"):
            raise ValueError("The ontology changed on disk. Reload it first.")
        action = request["action"]
        stage({"extract": "Discovering and validating witnesses", "support": "Counting RDF matches",
               "proofs": "Reconstructing bounded proofs"}[action])
        if action == "extract":
            result = extract_patterns(kg, ExtractionConfig.from_dict(request["configuration"]))
            result.export(directory / "catalogue.json.gz")
            payload = {}
        else:
            from paragraphqa.catalogue import pattern_from_view
            pattern = pattern_from_view(request["graph"])
            budget = ValidationBudget(**request["budget"])
            if action == "support":
                payload = recompute_support(kg, pattern, budget)
            else:
                result = reconstruct_proofs(kg, pattern, budget=budget, max_bindings=budget.bindings)
                payload = {"status": result["status"], "solutions": None}
                if result["solutions"] is not None:
                    payload["solutions"] = [
                        {"binding": {str(v): rdf_term(t) for v, t in binding.items()},
                         "triples": [[rdf_term(t) for t in triple] for triple in proof]}
                        for binding, proof in result["solutions"]
                    ]
    except Exception as error:
        payload = {"error": str(error)}
    (directory / "result.json").write_text(json.dumps(payload, ensure_ascii=False))


if __name__ == "__main__":
    run(Path(sys.argv[1]))

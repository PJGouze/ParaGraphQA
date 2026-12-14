"""Profile native verified references under a sequential Linux fork supervisor."""
import argparse
from collections import Counter
import ctypes
import math
import os
from pathlib import Path
import resource
import signal
import sys
import time
from unittest.mock import patch

from rdflib.plugins.stores.memory import Memory

from paragraphqa import Catalogue, ValidationBudget, load_kg
from paragraphqa.dataset.resume import read_json
from paragraphqa.patterns.model import rdf_term
from paragraphqa.sampling import catalogue_identity
from paragraphqa.sampling import capacity_profiles as api
from paragraphqa.templates import Template
from paragraphqa.templates.instance_model import instance_id, json_bytes
from paragraphqa.templates.instantiation import InstantiationConfig
from paragraphqa.templates.reference import ReferenceBudget, instantiate_reference
from paragraphqa.validation import Matcher


class Deadline(TimeoutError):
    pass


def atomic(path, document):
    temporary = path.with_suffix(".tmp")
    with temporary.open("xb") as file:
        file.write(json_bytes(document))
    temporary.replace(path)


def memory():
    fields = {}
    for line in Path("/proc/self/smaps_rollup").read_text().splitlines():
        field, _, value = line.partition(":")
        if field in {"Rss", "Pss", "Private_Dirty", "Shared_Dirty"}:
            fields[field + "_KiB"] = int(value.split()[0])
    return fields


def linux_worker(call, directory, seconds, address_space):
    """Fork one worker and commit a result only after successful exit and reaping."""
    if sys.platform != "linux" or len(list(Path("/proc/self/task").iterdir())) != 1:
        raise ValueError("V2 requires a single-threaded Linux process with procfs")
    directory.mkdir(mode=0o700)
    path = directory / "worker.json"
    started = time.monotonic()
    parent = os.getpid()
    stop_signals = {signal.SIGTERM, signal.SIGALRM, signal.SIGINT}
    previous = signal.pthread_sigmask(signal.SIG_BLOCK, stop_signals)
    pid = None
    reaped = expired = False
    try:
        pid = os.fork()
        if pid == 0:
            try:
                os.setsid()
                libc = ctypes.CDLL(None, use_errno=True)
                if libc.prctl(1, signal.SIGKILL, 0, 0, 0) != 0 or os.getppid() != parent:
                    os._exit(2)
                for sig in stop_signals:
                    signal.signal(sig, signal.SIG_DFL)
                signal.pthread_sigmask(signal.SIG_SETMASK, previous)
                resource.setrlimit(resource.RLIMIT_AS, (address_space, address_space))
                try:
                    value = call()
                    output = {"status": "returned", "value": value, "memory": memory()}
                except MemoryError:
                    output = {"status": "memory_limit"}
                except Exception as error:
                    output = {"status": "execution_error", "error_type": type(error).__name__}
                atomic(path, output)
                os._exit(0)
            except BaseException:
                os._exit(1)
        signal.pthread_sigmask(signal.SIG_SETMASK, previous)
        while True:
            remaining = started + seconds - time.monotonic()
            if remaining <= 0:
                expired = True
                break
            mask = signal.pthread_sigmask(signal.SIG_BLOCK, stop_signals)
            try:
                waited, status, usage = os.wait4(pid, os.WNOHANG)
                reaped = bool(waited)
            finally:
                signal.pthread_sigmask(signal.SIG_SETMASK, mask)
            if reaped:
                break
            time.sleep(min(.005, remaining))
    finally:
        signal.pthread_sigmask(signal.SIG_BLOCK, stop_signals)
        try:
            if pid and not reaped:
                try:
                    os.killpg(pid, signal.SIGKILL)
                except ProcessLookupError:
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                _, status, usage = os.wait4(pid, 0)
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, previous)
    code = os.waitstatus_to_exitcode(status)
    result = {"status": "timeout" if expired else "worker_failed", "exit_code": code, "reaped": True,
              "wall_seconds": time.monotonic() - started, "peak_rss_kib": usage.ru_maxrss,
              "cpu_seconds": usage.ru_utime + usage.ru_stime}
    if not expired and code == 0:
        try:
            output = read_json(path)
            if output["status"] not in {"returned", "memory_limit", "execution_error"}:
                raise ValueError("Unexpected status")
            result.update(output)
        except FileNotFoundError:
            result["status"] = "missing_worker_result"
        except (ValueError, KeyError, TypeError, OSError):
            result["status"] = "invalid_worker_result"
    return result


def checked_reference(outcome, kg, template, parameters):
    """Only a successful and complete native result can enter a positive profile."""
    status = outcome["status"]
    if status != "returned":
        return status, None
    row = outcome["value"]
    snapshot = kg.metadata["graph_sha256"]
    if (row["graph_fingerprint"], row["template_id"], row["parameters"], row["instance_id"]) != (
            snapshot, template.template_id, {str(k): rdf_term(v) for k, v in parameters.items()},
            instance_id(template, parameters, snapshot)):
        raise ValueError("Worker reference lineage differs")
    if api.verified(row):
        return ("verified_positive" if row["answerability"] == "positive" else "verified_empty"), row
    if row["stop_reasons"]["search"] == "bindings" or row["verification"].get("reason") == "oracle_bindings":
        return "binding_limit", None
    if row["verification"].get("reason") == "oracle_wall_time":
        return "oracle_wall_time", None
    if row["stop_reasons"]["answer_graph"]:
        return "incomplete_evidence", None
    return "incomplete_reference", None


def fingerprint_graph(graph):
    from hashlib import sha256
    lines = sorted(" ".join(term.n3() for term in row) for row in graph)
    return sha256("\n".join(lines).encode()).hexdigest()


def run(args):
    if sys.platform != "linux" or not hasattr(os, "fork"):
        raise ValueError("V2 requires Linux fork and procfs")
    if not all(math.isfinite(x) and x > 0 for x in (args.worker_seconds, args.wall_seconds)) or args.as_mib < 1:
        raise ValueError("Deadlines and address-space limit must be positive")
    cpus = sorted(os.sched_getaffinity(0))[:args.cpus]
    if len(cpus) != args.cpus or args.cpus < 1:
        raise ValueError("Insufficient CPUs")
    address_space = args.as_mib * 1024**2
    os.sched_setaffinity(0, cpus)
    resource.setrlimit(resource.RLIMIT_AS, (address_space, address_space))
    args.output.mkdir(mode=0o700)
    started = time.monotonic()
    profiles, statuses = [], Counter()
    snapshot = None
    attempts = 0

    def stop(_signal, _frame):
        raise Deadline("Supervisor interrupted or global deadline elapsed")

    for sig in (signal.SIGALRM, signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, stop)
    status = "stopped"
    try:
        signal.setitimer(signal.ITIMER_REAL, args.wall_seconds)
        kg = load_kg(args.kg)
        if type(kg.graph.store) is not Memory:
            raise ValueError("Only the native in-memory RDFLib Memory store is qualified")
        snapshot = kg.metadata["graph_sha256"]
        catalogue = Catalogue(read_json(args.catalogue))
        contract_doc = read_json(args.templates)
        if (catalogue.document["schema_version"] != "0.1.0" or contract_doc["schema_version"] not in ("0.1.0", "0.2.0")
                or catalogue.document["kg"]["graph_sha256"] != snapshot or contract_doc["graph_sha256"] != snapshot
                or contract_doc["pattern_catalogue_sha256"] != catalogue_identity(catalogue)
                or fingerprint_graph(kg.graph) != snapshot):
            raise ValueError("Snapshot or contract catalogue lineage differs")
        templates = {row["template"]["template_id"]: Template.from_document(row["template"])
                     for row in contract_doc["templates"]}
        if len(templates) != len(contract_doc["templates"]) or any(k != t.template_id for k, t in templates.items()):
            raise ValueError("Duplicate or incorrect contract identity")
        selected = args.template or list(templates)
        if len(selected) != len(set(selected)) or not set(selected) <= templates.keys() or not selected:
            raise ValueError("Select distinct existing templates")
        parent_before = memory()
        def mutation(*_a, **_kw):
            raise RuntimeError("Preloaded source graph is read-only")
        for method in ("add", "addN", "remove", "set", "parse", "update", "bind", "destroy"):
            setattr(kg.graph, method, mutation)
        profile = api.ProfileConfig(max_positive_references=args.anchors, seed=args.seed)
        discovery = InstantiationConfig(discovery=ValidationBudget(bindings=args.bindings, states=args.states,
                                                                   seconds=args.worker_seconds), seed=args.seed)
        reference = ReferenceBudget(search=discovery.discovery, max_graph_triples=args.ga_triples,
                                    max_oracle_bindings=args.oracle_bindings, oracle_seconds=args.worker_seconds)
        matcher = Matcher(kg.graph)

        def evaluate(graph, template, parameters, budget, **_kwargs):
            nonlocal attempts
            attempts += 1
            directory = args.output / f"worker-{attempts:06}"
            def compute():
                return instantiate_reference(graph, template, parameters, budget)
            outcome = linux_worker(compute, directory, args.worker_seconds, address_space)
            state, row = checked_reference(outcome, graph, template, parameters)
            statuses[state] += 1
            atomic(directory / "checkpoint.json", {**outcome, "status": state,
                                                    "admitted_positive": state == "verified_positive"})
            return row if row is not None else {}

        with patch.object(api, "instantiate_reference", evaluate):
            for ident in selected:
                row = api.profile_template(kg, templates[ident], profile, discovery, reference,
                                           matcher=matcher, measure=True)
                profiles.append(row)
                atomic(args.output / f"profile-{len(profiles):04}.json", row)
        if fingerprint_graph(kg.graph) != snapshot:
            raise ValueError("Parent snapshot changed")
        population = {"schema_version": "0.4.0", "scope": {"graph_fingerprint": snapshot,
                      "template_ids": selected, "complete": all(p["population_complete"] for p in profiles)},
                      "profiles": profiles}
        atomic(args.output / "population.json", population)
        status = "completed"
    except Deadline:
        status = "interrupted"
        raise
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        atomic(args.output / "execution.json", {"status": status, "snapshot": snapshot, "cpus": cpus,
              "worker_seconds": args.worker_seconds, "global_seconds": args.wall_seconds,
              "per_process_address_space_bytes": address_space, "attempts": attempts,
              "completed_profiles": len(profiles), "statuses": dict(statuses),
              "unknown_or_incomplete": sum(v for k, v in statuses.items() if not k.startswith("verified_"))
              + attempts - sum(statuses.values()), "wall_seconds": time.monotonic() - started,
              "parent_memory_before": locals().get("parent_before"), "parent_memory_at_exit": memory(),
              "peak_parent_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("kg", "catalogue", "templates", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--template", action="append")
    parser.add_argument("--worker-seconds", type=float, default=10)
    parser.add_argument("--wall-seconds", type=float, default=1800)
    parser.add_argument("--as-mib", type=int, default=3968)
    parser.add_argument("--cpus", type=int, default=2)
    parser.add_argument("--anchors", type=int, default=8)
    parser.add_argument("--bindings", type=int, default=2500)
    parser.add_argument("--states", type=int, default=16000)
    parser.add_argument("--ga-triples", type=int, default=12000)
    parser.add_argument("--oracle-bindings", type=int, default=2500)
    parser.add_argument("--seed", type=int, default=42)
    try:
        run(parser.parse_args())
    except (ValueError, OSError, KeyError, Deadline) as error:
        parser.exit(2, f"Bounded profiling stopped: {error}\n")


if __name__ == "__main__":
    main()

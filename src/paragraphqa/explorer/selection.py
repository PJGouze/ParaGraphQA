"""A selection scoped to one graph fingerprint, independent of visible cards."""
from paragraphqa import __version__


def selection_export(graph_hash, selection, engine_version=__version__):
    return {"schema_version": "0.1.0", "graph_sha256": graph_hash,
            "engine_version": engine_version, "pattern_ids": sorted(set(selection))}


def graph_transition(state, fingerprint):
    """Clear counters, selection and catalogue when an actual graph changes."""
    if state.get("active_hash") not in (None, fingerprint):
        for key in ("catalogue", "index", "selected_pattern", "measures", "proof_results", "selected_root", "measure_roots"):
            state.pop(key, None)
        state["selection"] = set()
    state["active_hash"] = fingerprint

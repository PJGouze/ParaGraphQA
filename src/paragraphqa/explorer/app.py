"""Streamlit UI for local discovery and evidence inspection."""
import argparse
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import tempfile

import streamlit as st
from rdflib import Variable
from rdflib.exceptions import ParserError

from paragraphqa import ExtractionConfig, ValidationBudget, __version__, graph_view, load_kg, validate_witness
from paragraphqa.catalogue import pattern_from_view
from paragraphqa.patterns.model import decode_term
from paragraphqa.explorer.catalogue_view import (
    Filters, directed_cycle, filter_patterns, index_catalogue, matches_kg, overview, paginate,
    public_metadata, read_catalogue,
)
from paragraphqa.explorer.evidence_view import witness_fields, witness_view
from paragraphqa.explorer.graph_view import interactive_html, thumbnail
from paragraphqa.explorer.selection import graph_transition
from paragraphqa.explorer.composer import render as render_composer, reset_composer
from paragraphqa.explorer.worker import Job

VIEWS = ("Knowledge Graph Overview", "Semantic Pattern Catalogue", "Pattern Inspector",
         "Evidence Explorer", "Dataset Composer")
STATE = st.session_state

THEME = """
<style>
[data-testid="stSidebar"] { background: #edf4f1; border-right: 1px solid #d7e5df; }
[data-testid="stSidebar"] [data-testid="stHeading"] h2 {color:#153a32; font-size:1.38rem;}
[data-testid="stMainBlockContainer"] {max-width: 1360px; padding-top: 2.3rem;}
[data-testid="stVerticalBlockBorderWrapper"] {border-color:#d9e5df;}
[data-testid="stMetric"] {background:#f4f8f6;border:1px solid #dce9e3;border-radius:.5rem;padding:.7rem .9rem;}
h1 {letter-spacing:-.045em;color:#173b34;} h2,h3{color:#254d43;}
.eyebrow {color:#356e60;text-transform:uppercase;font-size:.72rem;font-weight:700;letter-spacing:.14em;margin-bottom:.3rem;}
</style>
"""


def cancel_workspace_job():
    job = STATE.pop("job", None)
    if job:
        job.stop()


def set_catalogue(catalogue):
    kg = STATE.get("kg")
    if kg and not matches_kg(catalogue, kg):
        raise ValueError("Catalogue and loaded RDF graph fingerprints differ")
    cancel_workspace_job()
    graph_transition(STATE, catalogue.document["kg"]["graph_sha256"])
    reset_composer(STATE)
    STATE["catalogue"] = catalogue
    STATE["index"] = index_catalogue(catalogue)
    ids = {r["identifier"] for r in STATE["index"]}
    STATE["selection"] &= ids
    for key in ("selected_pattern", "selected_root", "measures", "proof_results", "measure_roots"):
        STATE.pop(key, None)
    STATE["page"] = 1


def set_kg(source, fmt=None, ontology=None):
    kg = load_kg(source, format=fmt, ontology=ontology)
    if STATE.get("active_hash") not in (None, kg.metadata["graph_sha256"]):
        cancel_workspace_job()
        reset_composer(STATE)
    graph_transition(STATE, kg.metadata["graph_sha256"])
    STATE["kg"] = kg
    STATE["overview"] = overview(kg)
    STATE["source"], STATE["format"], STATE["ontology"] = str(source), fmt, str(ontology) if ontology else None
    STATE["source_label"] = Path(source).name


def stage_upload(upload):
    root = Path(STATE["upload_directory"].name)
    raw = upload.getvalue()
    if len(raw) > 64 * 1024 * 1024:
        raise ValueError("Uploaded file exceeds 64 MiB")
    suffix = Path(upload.name).suffix.lower()
    file = root / (sha256(raw).hexdigest() + suffix)
    if not file.exists():
        file.write_bytes(raw)
    return file


def load_paths(source, catalogue, ontology=None):
    if STATE.get("job"):
        STATE.pop("job").stop()
    if source:
        set_kg(source, ontology=ontology)
    elif ontology and STATE.get("source"):
        set_kg(STATE["source"], fmt=STATE["format"], ontology=ontology)
    elif ontology:
        raise ValueError("Load an RDF graph before loading a separate ontology.")
    if catalogue:
        set_catalogue(read_catalogue(Path(catalogue).read_bytes()))


def navigate(label, pattern=None):
    if pattern:
        STATE["selected_pattern"] = pattern
    STATE["view"] = label


def request_job(action, wall, **details):
    kg = STATE.get("kg")
    if not kg:
        st.error("Load the matching RDF graph first.")
        return
    request = {"action": action, "source": STATE["source"], "format": STATE["format"],
               "ontology": STATE["ontology"], "graph_sha256": kg.metadata["graph_sha256"],
               "ontology_sha256": kg.ontology.metadata["graph_sha256"] if kg.ontology else None, **details}
    STATE["job"] = Job(request, wall)


@st.fragment(run_every="1s")
def job_status():
    if not STATE.get("job"):
        return
    job = STATE["job"]
    status, payload = job.poll()
    if status == "running":
        col, cancel = st.columns([5, 1])
        col.info(payload)
        if cancel.button("Cancel operation", key="cancel-job"):
            job.stop()
            STATE.pop("job")
            STATE["job_message"] = ("warning", "Operation cancelled.")
            st.rerun()
        return
    STATE.pop("job")
    if status == "done":
        if job.action == "extract":
            set_catalogue(payload)
            cache = STATE.setdefault("catalogue_cache", {})
            cache.clear()
            cache[STATE["pending_cache_key"]] = payload
        else:
            key = "measures" if job.action == "support" else "proof_results"
            STATE.setdefault(key, {})[STATE["pending_pattern"]] = payload
            if job.action == "support":
                STATE.setdefault("measure_roots", {})[STATE["pending_pattern"]] = STATE.get("pending_root")
        STATE["job_message"] = ("success", "Operation complete.")
    else:
        STATE["job_message"] = ("warning", "Wall-clock limit reached." if status == "timeout" else payload)
    st.rerun()


def sidebar():
    with st.sidebar:
        st.header("ParaGraphQA Explorer")
        st.radio("Workspace", VIEWS, key="view")
        st.divider()
        kg = STATE.get("kg")
        cat = STATE.get("catalogue")
        st.caption("Current workspace")
        st.write(STATE["source_label"] if kg and STATE["source"] else "No RDF file loaded")
        if cat:
            st.caption(f"{len(cat.document['patterns']):,} catalogue patterns")
        st.caption(f"{len(STATE['selection'])} selected for dataset composition")


def load_form():
    with st.expander("Load local RDF or a catalogue", expanded=not STATE.get("kg") and not STATE.get("catalogue")):
        with st.form("load"):
            a, b = st.columns(2)
            graph = a.file_uploader("Knowledge graph", type=["ttl", "nt"])
            ontology = a.file_uploader("Optional separate ontology", type=["ttl", "nt"])
            catalogue = b.file_uploader("Pattern catalogue", type=["json", "gz"])
            clicked = st.form_submit_button("Load files", type="primary")
        if clicked:
            try:
                load_paths(stage_upload(graph) if graph else None,
                           stage_upload(catalogue) if catalogue else None,
                           stage_upload(ontology) if ontology else None)
                if graph:
                    STATE["source_label"] = Path(graph.name).name
                if graph or catalogue or ontology:
                    STATE["job_message"] = ("success", "Files loaded.")
                    st.rerun()
                st.info("Choose an RDF file or a catalogue.")
            except (OSError, TypeError, ValueError, SyntaxError, ParserError, RecursionError) as error:
                st.error(str(error))


def extraction_form(kg):
    default = ExtractionConfig.profile("deterministic")
    with st.expander("Extraction configuration", expanded=STATE.get("extraction_open", False)):
        with st.form("extraction"):
            cols = st.columns(3)
            max_arcs = cols[0].number_input("Maximum arcs", 1, 8, default.max_arcs)
            max_vars = cols[1].number_input("Maximum variables", 1, 8, default.max_variables)
            support = cols[2].number_input("Minimum support", 1, 10000, default.min_support)
            cols = st.columns(3)
            cs = cols[0].checkbox("Characteristic Sets", True)
            composition = cols[1].checkbox("Multi-center composition", True)
            seed = cols[2].number_input("Seed", value=0, step=1)
            cols = st.columns(3)
            operations = cols[0].number_input("Maximum composition operations", 1, 2000000, default.discovery_operations)
            degree = cols[1].number_input("Maximum composition degree", 1, 2000, default.max_degree)
            family = cols[2].number_input("Candidates per composition family", 1, 5000, default.per_composition_family)
            cols = st.columns(3)
            signature = cols[0].number_input("Candidates per signature and width", 1, 20000, default.per_signature_width)
            star_width = cols[1].number_input("Candidates per star width", 1, 20000, default.per_star_width)
            centers = cols[2].number_input("Maximum composition centers", 1, 100000, default.max_centers)
            cols = st.columns(3)
            cycles = cols[0].number_input("Cycle family multiplier", 1, 20, default.cycle_multiplier)
            wall = cols[1].number_input("Worker deadline (seconds)", 1, 300, 60)
            discovery = cols[2].number_input("Composition deadline (0 = deterministic)", 0, 240, 0)
            run = st.form_submit_button("Run extraction", disabled=bool(STATE.get("job")), type="primary")
        if not run:
            return
        STATE["extraction_open"] = True
        try:
            config = asdict(ExtractionConfig(max_arcs=max_arcs, max_variables=max_vars, min_support=support,
                                             characteristic_sets=cs, composition=composition, seed=seed,
                                             discovery_operations=operations, max_degree=degree,
                                             per_composition_family=family, per_signature_width=signature,
                                             per_star_width=star_width, max_centers=centers, cycle_multiplier=cycles,
                                             discovery_seconds=discovery or None))
            ontology_hash = kg.ontology.metadata["graph_sha256"] if kg.ontology else None
            key = (kg.metadata["graph_sha256"], ontology_hash, __version__, json.dumps(config, sort_keys=True))
            cached = STATE.get("catalogue_cache", {}).get(key)
            if cached:
                set_catalogue(cached)
                STATE["job_message"] = ("success", "Loaded cached extraction for this graph and configuration.")
            else:
                STATE["pending_cache_key"] = key
                request_job("extract", wall, configuration=config)
            st.rerun()
        except (ValueError, OSError) as error:
            st.error(str(error))


def overview_page():
    st.title(VIEWS[0])
    st.caption("Load an RDF graph, inspect its explicit contents, or open an existing pattern catalogue.")
    load_form()
    kg, cat = STATE.get("kg"), STATE.get("catalogue")
    if not kg and not cat:
        return
    meta = kg.metadata if kg else cat.document["kg"]
    for cols, fields in ((st.columns(4), ("triples", "resources", "predicates", "iri_terms")),
                         (st.columns(4), ("blank_nodes", "literals", "explicit_classes", "lexical_subjects"))):
        labels = {"iri_terms": "URI terms", "lexical_subjects": "Subjects with lexical annotations"}
        for col, field in zip(cols, fields):
            value = meta.get(field)
            col.metric(labels.get(field, field.replace("_", " ").title()), f"{len(value) if isinstance(value, dict) else value:,}"
                       if isinstance(value, (dict, int)) else "Unknown")
    st.caption("Graph SHA-256")
    st.code(meta["graph_sha256"], language=None)
    if kg and cat:
        st.success("The loaded graph matches the catalogue fingerprint.")
    if kg and kg.ontology:
        st.info(f"Separate ontology · {kg.ontology.metadata['triples']:,} explicit triples. No inference applied.")
    if not kg:
        st.info("Only the catalogue is loaded. Load its matching RDF file to discover or recount patterns.")
    detail = STATE.get("overview", {}) if kg else {}
    for label, values in (("Explicit classes", meta["explicit_classes"]), ("Predicates", detail.get("predicates")),
                          ("Namespaces used in RDF terms", detail.get("namespaces")),
                          ("Registered prefixes", dict(meta["namespaces"])),
                          ("Lexical annotation predicates", detail.get("lexical_predicates"))):
        with st.expander(label):
            if values is None:
                st.caption("Available when the RDF graph is loaded.")
            else:
                st.dataframe([{"RDF term": term, "Value": count} for term, count in values.items()],
                             hide_index=True, width="stretch")
    with st.expander("Parser diagnostics"):
        st.json(meta["parse_warnings"])
    if kg:
        extraction_form(kg)
    if cat:
        with st.expander("Extraction limits and truncation"):
            st.json(cat.document["limits"])
        st.download_button("Download portable metadata", json.dumps(public_metadata(cat), indent=2),
                           "catalogue-metadata.json", mime="application/json")


def toggle_selection(identifier):
    chosen = STATE["selection"]
    if identifier in chosen:
        chosen.remove(identifier)
    else:
        chosen.add(identifier)


def filter_choices(rows, key):
    return ["", *sorted({v for row in rows for v in row[key]})]


def reset_filters():
    for key in list(STATE):
        if key.startswith("filter_"):
            STATE.pop(key)
    STATE["page"] = 1


def catalogue_page(catalogue):
    st.title(VIEWS[1])
    rows = STATE["index"]
    top = catalogue.document["statistics"]["topologies"]
    cols = st.columns(3)
    cols[0].metric("Patterns", f"{len(rows):,}")
    cols[1].metric("Topology families", len(top))
    cols[2].metric("Selected motifs", len(STATE["selection"]))
    with st.expander("Topology distribution"):
        st.dataframe([{"Topology": name, "Patterns": n} for name, n in sorted(top.items())],
                     hide_index=True, width="stretch")
    search, family, reset = st.columns([4, 2, 1])
    q = search.text_input("Search identifiers, URIs or labels", key="filter_query")
    topo = family.selectbox("Topology", ["", *sorted(top)], key="filter_topology", format_func=lambda x: x or "All")
    reset.button("Reset filters", on_click=reset_filters)
    with st.expander("More filters"):
        a, b, c = st.columns(3)
        arcs = a.selectbox("Arcs", [None, *sorted({row["arcs"] for row in rows})], key="filter_arcs")
        variables = b.selectbox("Variables", [None, *sorted({row["variables"] for row in rows})], key="filter_vars")
        pred = c.selectbox("Predicate URI", filter_choices(rows, "predicates"), key="filter_pred")
        a, b, c = st.columns(3)
        cls = a.selectbox("Observed class", filter_choices(rows, "classes"), key="filter_class")
        required = b.selectbox("Effective type", filter_choices(rows, "types"), key="filter_type")
        method = c.selectbox("Discovery method", filter_choices(rows, "methods"), key="filter_method")
        a, b, c = st.columns(3)
        status = a.selectbox("Counting status", ["", "exact", "partial", "unknown", "error"], key="filter_status")
        availability = b.selectbox("Support availability", ["", "known", "unknown"], key="filter_avail")
        minimum = c.number_input("Minimum exact support (optional)", min_value=0, value=None, key="filter_min")
        basis = st.radio("Support measure", ["bindings", "root_centers"], horizontal=True, key="filter_basis",
                         format_func=lambda key: "BGP bindings" if key == "bindings" else "Largest archived root count")
        a, b = st.columns(2)
        literals = a.selectbox("Literals in pattern or witness", [None, True, False], key="filter_literals")
        shared = b.selectbox("Shared variables", [None, True, False], key="filter_shared")
    filters = Filters(q, topo, arcs, variables, pred, cls, required, method, status, minimum, availability, literals, shared, basis)
    if STATE.get("filters") != filters:
        STATE["page"] = 1
        STATE["filters"] = filters
    matches = filter_patterns(rows, filters, STATE.get("measures"))
    matching_ids = {row["identifier"] for row in matches}
    add, remove = st.columns(2)
    add.button("Select all matches", disabled=not matching_ids,
               on_click=STATE["selection"].update, args=(matching_ids,))
    remove.button("Remove all matches", disabled=not (matching_ids & STATE["selection"]),
                  on_click=STATE["selection"].difference_update, args=(matching_ids,))
    visible, page, pages = paginate(matches, STATE.get("page", 1), 9)
    left, center, right = st.columns([1, 5, 1])
    left.button("Previous", disabled=page == 1, on_click=lambda: STATE.update(page=page - 1))
    center.caption(f"{len(matches):,} matching patterns · Page {page:,} of {pages:,}")
    right.button("Next", disabled=page == pages, on_click=lambda: STATE.update(page=page + 1))
    mode = st.segmented_control("Catalogue layout", ("Grid", "Table"), default="Grid", label_visibility="collapsed")
    if mode == "Table":
        st.dataframe([{"ID": r["identifier"], "Topology": r["family"], "Arcs": r["arcs"], "Variables": r["variables"],
                       "Predicates": ", ".join(sorted(r["predicates"])),
                       "Support": STATE.get("measures", {}).get(r["identifier"], {}).get(
                           "distinct_bindings", r["record"]["validation"]["distinct_bindings"]),
                       "Method": ", ".join(sorted(r["methods"]))} for r in visible], hide_index=True, width="stretch")
    else:
        for offset in range(0, len(visible), 3):
            for col, row in zip(st.columns(3), visible[offset:offset + 3]):
                with col.container(border=True):
                    card(row)
    if not visible:
        st.info("No pattern matches these filters.")


def card(row):
    identifier, record = row["identifier"], row["record"]
    st.image(thumbnail(record["graph"]), width="stretch")
    st.markdown(f"**{row['family'].replace('_', ' ').title()}**")
    st.caption(f"{row['arcs']} arcs · {row['variables']} variables")
    st.code(identifier, language=None)
    short = [p.rsplit("/", 1)[-1].rsplit("#", 1)[-1] for p in sorted(row["predicates"])]
    st.caption(" · ".join(short))
    measured = STATE.get("measures", {}).get(identifier, {})
    value = measured.get("distinct_bindings", record["validation"]["distinct_bindings"])
    count = f"{value:,} bindings" if value is not None else "Support unknown"
    st.caption(f"Witness {record['validation']['witness_status']} · {count}")
    root_counts = sorted({item["distinct_centers"] for item in record["possible_roots"]
                          if item["distinct_centers"] is not None})
    if root_counts:
        st.caption("Root centers " + " / ".join(map(str, root_counts)))
    st.caption(" · ".join(sorted(row["methods"])))
    a, b = st.columns(2)
    a.button("Inspect", key="inspect_" + identifier, on_click=navigate, args=(VIEWS[2], identifier))
    b.button("Remove" if identifier in STATE["selection"] else "Select", key="select_" + identifier,
             on_click=toggle_selection, args=(identifier,))


def current_record(catalogue):
    ids = [x["identifier"] for x in STATE["index"]]
    if not ids:
        return None, None
    wanted = STATE.get("selected_pattern")
    field = "inspector-pattern-" + str(wanted or "initial")
    identifier = st.selectbox("Pattern identifier", ids, index=ids.index(wanted) if wanted in ids else 0,
                              key=field)
    return identifier, catalogue.inspect(identifier)


def show_graph(view, *, topology=False, show_types=True):
    st.iframe(interactive_html(view, topology=topology, show_types=show_types),
              height=455, alt="Interactive RDF motif")


def validation_panel(catalogue, identifier, record):
    with st.expander("Support and validation", expanded=True):
        roots = {r["id"]: r for r in record["possible_roots"]}
        choice = st.selectbox("Distinguished root", [None, *roots], key=identifier + "-root",
                              format_func=lambda root: "No root (whole motif)" if root is None
                              else " / ".join(roots[root]["node_ids"]))
        if choice:
            centers = roots[choice]["distinct_centers"]
            st.caption(f"Archived distinct centers · {centers if centers is not None else 'Unknown'}")
        with st.form(identifier + "-support"):
            a, b, c = st.columns(3)
            bindings = a.number_input("Binding limit", 1, 50000, 2500)
            states = b.number_input("State limit", 1, 1000000, 16000)
            seconds = c.number_input("Worker deadline (seconds)", 1, 120, 15)
            clicked = st.form_submit_button("Recalculate support", type="primary",
                                           disabled=not STATE.get("kg") or bool(STATE.get("job")))
        if clicked:
            STATE["pending_pattern"] = identifier
            STATE["pending_root"] = choice
            request_job("support", seconds, graph=graph_view(catalogue.pattern(choice or identifier)),
                        budget=asdict(ValidationBudget(bindings, states)))
            st.rerun()
        result = STATE.get("measures", {}).get(identifier)
        if result:
            root_id = STATE.get("measure_roots", {}).get(identifier)
            st.caption("Last recount · " + (root_id if root_id else "whole motif"))
        if not result:
            result = {**record["validation"], "status": record["validation"]["support_status"]}
        data = {"Status": result["status"], "Distinct bindings": result.get("distinct_bindings"),
                "Distinct proofs": result.get("distinct_proofs"), "Images by variable": result.get("images_by_variable"),
                "Injective MNI": result.get("injective_mni"), "Distinct centers": result.get("distinct_centers"),
                "Bindings lower bound": result.get("bindings_lower_bound"), "Budget exceeded": result["budget_exceeded"]}
        st.json({k: "Unknown" if v is None else v for k, v in data.items()})


def inspector(catalogue):
    st.title(VIEWS[2])
    identifier, record = current_record(catalogue)
    if not record:
        return
    a, b, c = st.columns([2, 2, 3])
    a.caption("Primary topology")
    a.write(record["topology"]["family"].replace("_", " ").title())
    b.caption("Directed cycle")
    b.write("Yes" if directed_cycle(record["graph"]) else "No")
    c.caption("Topology tags")
    c.write(", ".join(record["topology"]["tags"]) or "None")
    st.button("Remove from selection" if identifier in STATE["selection"] else "Add to selection",
              on_click=toggle_selection, args=(identifier,), key="inspector-select")
    layer = st.segmented_control("Graph layer", ("Topology", "Relational & semantic", "RDF witness"),
                                 default="Relational & semantic")
    if layer == "RDF witness":
        if record["evidence"]:
            show_graph(witness_view(record["evidence"][0]))
        else:
            st.info("No archived witness.")
    else:
        show_types = st.toggle("Show effective type edges", value=True) if layer != "Topology" else False
        show_graph(record["graph"], topology=layer == "Topology", show_types=show_types)
    st.caption("Circle · variable. Rounded rectangle · IRI. Diamond · blank node. Square · literal. "
               "Dashed arrow · type edge. Thick border · shared variable.")
    with st.expander("Identifiers and provenance"):
        st.json({"identifiers": record["identifiers"], "provenance": record["provenance"],
                 "possible_roots": record["possible_roots"],
                 "relational_topology": pattern_from_view(record["graph"]).topology_ids()})
    with st.expander("Question orientations"):
        budget = st.number_input("Assignment budget", min_value=1, max_value=4096, value=256,
                                 key="inspector-orientation-budget")
        kg = STATE.get("kg")
        can_type = kg is not None and matches_kg(catalogue, kg)
        typed = st.checkbox("Include witnessed class variant", disabled=not can_type)
        if st.button("Enumerate orientations", key="inspector-enumerate"):
            from paragraphqa.templates.catalogue import generate_template_catalogue
            from paragraphqa.templates.role_assignment import RoleConfig

            config = RoleConfig(multivariable=True, max_patterns=2 if typed else 1, max_assignments=budget)
            report = generate_template_catalogue(catalogue, [record["identifiers"]["semantic_pattern_id"]],
                                                 config, typing_kg=kg if typed and can_type else None).document
            st.json(report["truncation"])
            for source, details in report["sources"].items():
                st.write(source)
                st.json(details["statistics"])
                st.dataframe(details["candidates"], hide_index=True)
    if st.toggle("Show semantic annotations", value=True):
        left, right = st.columns(2)
        with left:
            st.markdown("**Effective constraints**")
            st.json(record["effective_constraints"])
        with right:
            st.markdown("**Observed witness profiles**")
            st.json(record["observed_profiles"], expanded=False)
    st.button("Open evidence", on_click=navigate, args=(VIEWS[3], identifier), key="open-evidence")
    validation_panel(catalogue, identifier, record)


def evidence(catalogue):
    st.title(VIEWS[3])
    identifier, record = current_record(catalogue)
    if not record:
        return
    kg = STATE.get("kg")
    st.caption("An archived witness establishes existence. It has no question parameters or answer roles.")
    st.caption("Catalogue graph SHA-256")
    st.code(catalogue.document["kg"]["graph_sha256"], language=None)
    witnesses = record["evidence"]
    if witnesses:
        number = st.selectbox("Archived witness", range(len(witnesses)), format_func=lambda i: f"Witness {i + 1}")
        witness = witnesses[number]
        data = witness_fields(record, witness)
        time_status = data["verification"]
        if kg:
            bindings = {Variable(key): decode_term(value) for key, value in witness["binding"].items()}
            time_status = validate_witness(kg, catalogue.pattern(identifier), bindings)["status"]
        st.write(f"Witness verification · {time_status}")
        show_graph(witness_view(witness))
        st.subheader("SPARQL pattern")
        st.code(data["sparql"], language="sparql")
        for label, field in (("Variable bindings", "binding"), ("Ground RDF triples", "triples"),
                             ("Effective constraints", "constraints")):
            with st.expander(label):
                st.json(data[field])
    else:
        st.info("No archived witness for this pattern.")
    with st.form(identifier + "-proofs"):
        a, b = st.columns(2)
        maximum = a.number_input("Maximum reconstructed bindings", 1, 200, 20)
        deadline = b.number_input("Proof worker deadline (seconds)", 1, 120, 15)
        clicked = st.form_submit_button("Reconstruct bounded proofs", disabled=not kg or bool(STATE.get("job")))
    if clicked:
        STATE["pending_pattern"] = identifier
        request_job("proofs", deadline, graph=record["graph"], budget=asdict(ValidationBudget(bindings=maximum)))
        st.rerun()
    result = STATE.get("proof_results", {}).get(identifier)
    if result:
        if result.get("solutions") is None:
            st.warning("Proofs are outside the current budget. The archived witness remains available.")
        elif not result["solutions"]:
            st.info("No proof found.")
        else:
            st.success(f"{len(result['solutions'])} reconstructed bindings")
            choice = st.selectbox("Reconstructed proof", range(len(result["solutions"])),
                                  format_func=lambda i: f"Proof {i + 1}")
            proof = result["solutions"][choice]
            show_graph(witness_view(proof))
            st.json(proof, expanded=False)


def composer(catalogue):
    st.title(VIEWS[4])

    def recount(identifier, budget, root):
        STATE["pending_pattern"] = identifier
        STATE["pending_root"] = root
        request_job("support", 15, graph=graph_view(catalogue.pattern(root or identifier)), budget=asdict(budget))

    render_composer(catalogue, STATE, lambda identifier: navigate(VIEWS[2], identifier), toggle_selection, recount)


def main():
    st.set_page_config(page_title="ParaGraphQA Explorer", layout="wide")
    st.html(THEME)
    if "explorer_initialized" not in STATE:
        STATE["explorer_initialized"] = True
        STATE["upload_directory"] = tempfile.TemporaryDirectory(prefix="kgrag-input-")
        STATE["selection"] = set()
        parser = argparse.ArgumentParser(add_help=False)
        parser.add_argument("--kg")
        parser.add_argument("--catalogue")
        arguments, _ = parser.parse_known_args()
        try:
            load_paths(arguments.kg, arguments.catalogue)
        except (ValueError, OSError, TypeError, SyntaxError, ParserError, RecursionError) as error:
            STATE["job_message"] = ("error", str(error))
    sidebar()
    st.html('<div class="eyebrow">ParaGraphQA / Local workspace</div>')
    if STATE.get("job_message"):
        level, message = STATE["job_message"]
        getattr(st, level)(message)
    if STATE.get("job"):
        job_status()
    view = STATE["view"]
    catalogue = STATE.get("catalogue")
    if view == VIEWS[0]:
        overview_page()
    elif not catalogue:
        st.title(view)
        st.info("Open a catalogue or run discovery in Knowledge Graph Overview.")
        st.button("Go to overview", on_click=navigate, args=(VIEWS[0],))
    else:
        {
            VIEWS[1]: catalogue_page, VIEWS[2]: inspector, VIEWS[3]: evidence, VIEWS[4]: composer,
        }[view](catalogue)


if __name__ == "__main__":
    main()

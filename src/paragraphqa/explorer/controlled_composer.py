"""Verified population workflow in the existing Dataset Composer."""
import json

import streamlit as st

from ..sampling.capacity_profiles import DIMENSIONS
from ..sampling.controlled_cli import profile_job
from ..sampling.controlled_composer import compose_verified
from ..templates.catalogue import generate_template_catalogue
from ..templates.role_assignment import RoleConfig


def render(catalogue, state, prefix):
    with st.expander("Verified multidimensional composition"):
        return _render(catalogue, state, prefix + "verified_")


def _render(catalogue, state, key):
    selection, kg = state.get("selection", set()), state.get("kg")
    try:
        typed = st.checkbox("Include witnessed class variants", disabled=kg is None, key=key+"typed")
        if st.button("Discover orientations for selected motifs", disabled=not selection, key=key+"orient"):
            state[key+"templates"] = generate_template_catalogue(
                catalogue, selection, RoleConfig(multivariable=True, max_per_pattern=128),
                typing_kg=kg if typed else None)
        templates = state.get(key+"templates")
        if templates is None:
            st.caption("Select motifs from the catalogue to discover their orientations.")
            return
        st.json(templates.document["truncation"], expanded=False)
        entries = {entry["template"]["template_id"]: entry["template"] for entry in templates.document["templates"]}
        picked = st.multiselect("Question templates", entries, key=key+"selected",
                               format_func=lambda value: f"{value} · {', '.join(entries[value]['answer_variables'])}")
        job = st.text_area("Profile configuration JSON", value="{}", key=key+"profile_cfg",
                           help="Optional profile, discovery, reference and negative_policy objects.")
        if st.button("Profile selected templates", disabled=not (kg and picked), key=key+"profile"):
            state[key+"population"] = profile_job(kg, templates, picked, json.loads(job), measure=True)
            state[key+"profile_selection"] = list(picked)
            state[key+"profile_configuration"] = job
            state.pop(key+"result", None)
        population = state.get(key+"population")
        if population is None or state.get(key+"profile_selection") != list(picked) or state.get(key+"profile_configuration") != job:
            return
        st.dataframe([{"Template": p["template_id"], "Positive observed": p["positive_formal"]["observed_lower_bound"],
                       "Positive status": p["positive_formal"]["status"],
                       "Negative observed": p["negative_formal"]["observed_lower_bound"],
                       "Negative status": p["negative_formal"]["status"],
                       "Portable observed": p["portable"]["observed_lower_bound"],
                       "Portable status": p["portable"]["status"],
                       "Verified references": p["verified_references"]["observed_lower_bound"]}
                      for p in population["profiles"]], hide_index=True)
        with st.expander("Ga and answer-cardinality histograms"):
            st.json({p["template_id"]: {"histograms": p["histograms"], "structural_features": p["features"]}
                     for p in population["profiles"]}, expanded=False)
        st.download_button("Download profiled population", json.dumps(population), "population.json",
                           mime="application/json", key=key+"population_download")
        st.caption("Quota dimensions · " + ", ".join(DIMENSIONS))
        text = st.text_area("Composition objectives JSON", value='{"target": 0, "distributions": []}',
                            key=key+"config", help="Each distribution contains named buckets with where selectors and counts or weights.")
        if st.button("Check feasibility and compose", key=key+"run"):
            state[key+"result"] = compose_verified([population], json.loads(text), measure=True)
            state[key+"evaluated_config"] = text
        result = state.get(key+"result")
        if result is None or state.get(key+"evaluated_config") != text:
            return
        st.write(result["feasibility"], result["allocation_status"])
        for group in result["distributions"]:
            st.write(group["name"])
            st.dataframe(group["buckets"], hide_index=True)
            st.write({"TV": group["tv"], "Quota fulfilment": group["quota_fulfilment"]})
        if result["proposal"] and not result["approval"]:
            alternatives = {item["proposal_id"]: item for item in result["alternatives"]}
            choice = st.selectbox("Proposed adjustment", alternatives, key=key+"alternative",
                                  format_func=lambda item: alternatives[item]["method"].replace("_", " "))
            st.json(alternatives[choice], expanded=False)
            reason = st.text_input("Approval reason", key=key+"reason")
            if st.button("Approve adjustment and compose", disabled=not reason.strip(), key=key+"approve"):
                state[key+"result"] = compose_verified(
                    [population], json.loads(text),
                    approval={"proposal_id": choice, "reason": reason},
                    measure=True)
                st.rerun()
        job = None
        if result["selected"] and kg is not None:
            from .question_review import render as render_questions

            report = render_questions(kg, result, templates, state, key)
            if report is not None:
                reports = {row["lineage"]["instance_id"]: row for row in report["reports"]}
                job = [{"template": entries[reference["template_id"]], "reference": reference,
                        "report": reports[reference["instance_id"]]}
                       for row in result["selected"] for reference in (row["instance"],)]
        st.download_button("Download composition report", json.dumps(result), "composition.json",
                           mime="application/json", key=key+"download")
        if job is not None:
            return job, {name: value for name, value in result.items() if name not in ("selected", "costs")}
    except (ValueError, KeyError, TypeError, ZeroDivisionError) as error:
        st.error(str(error))

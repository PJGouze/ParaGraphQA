"""Dataset Composer controls backed by the structural sampling API."""
from collections import Counter
from dataclasses import asdict
from fractions import Fraction
import json

import streamlit as st

from paragraphqa.sampling import (
    MEASURES, STRATA, STRATEGIES, build_plan, config_from_dict, make_selection, records, representative_root,
    validate_plan, validate_selection,
)
from .graph_view import thumbnail
from .capacity import render as render_capacity
from .controlled_composer import render as render_verified
from .dataset_export import render as render_dataset_export


def reset_composer(state):
    state["composition_epoch"] = state.get("composition_epoch", 0) + 1
    for key in list(state.keys()):
        if key.startswith("composer_"):
            state.pop(key, None)


def distribution_rows(distribution, target=0):
    totals = {key: sum(row[key] for row in distribution.values())
              for key in ("catalogue", "selected", "allocated")}
    return [{"Group": label,
             "Catalogue": row["catalogue"],
             "Catalogue %": round(100 * row["catalogue"] / (totals["catalogue"] or 1), 2),
             "Selection": row["selected"],
             "Selection %": round(100 * row["selected"] / (totals["selected"] or 1), 2),
             "Requested": round(float(target * Fraction(row["target_share"])), 2),
             "Requested %": round(float(100 * Fraction(row["target_share"])), 2),
             "Allocated": row["allocated"],
             "Allocated %": round(100 * row["allocated"] / (totals["allocated"] or 1), 2)}
            for label, row in distribution.items()]


def observations(state, ids, measure, by_id):
    result = {}
    for identifier in ids:
        measured = state.get("measures", {}).get(identifier)
        root = representative_root(by_id[identifier]) if measure == "distinct_centers" else None
        if measured and state.get("measure_roots", {}).get(identifier) == root:
            count = measured.get(measure)
            status = measured["status"] if measured["status"] != "exact" or count is not None else "unknown"
            result[identifier] = {"measure": measure, "status": status,
                                  "count": count if status == "exact" else None}
            if root:
                result[identifier]["root_id"] = root
    return result


def render(catalogue, state, inspect, toggle, recount):
    prefix = f"composer_{state.get('composition_epoch', 0)}_"
    by_id = records(catalogue)
    selected = state["selection"]
    st.metric("Selected motifs", len(selected))
    st.caption("Quotas describe the requested structure. Question capacity is unknown until templates are defined.")
    selection = make_selection(catalogue, selected)
    selection_file = st.file_uploader("Selection or generation plan JSON", type="json", key=prefix + "upload")
    if st.button("Import JSON", disabled=selection_file is None):
        try:
            imported = json.loads(selection_file.getvalue())
            if isinstance(imported, dict) and "configuration" in imported:
                plan = validate_plan(catalogue, imported)
                selection = plan["selection"]
                state["composer_config"] = plan["configuration"]
                state["composer_observations"] = plan["support_observations"]
                state["composition_epoch"] = state.get("composition_epoch", 0) + 1
            else:
                selection = validate_selection(catalogue, imported)
            state["selection"] = set(selection["pattern_ids"])
            st.rerun()
        except (ValueError, UnicodeError) as error:
            st.error(str(error))
    st.download_button("Export selection JSON", json.dumps(selection, indent=2),
                       "pattern-selection.json", mime="application/json")
    with st.expander("Selected patterns", expanded=True):
        if selected:
            ids = sorted(selected)
            pages = (len(ids) - 1) // 6 + 1
            page = st.number_input("Selection page", 1, pages, 1, key=prefix + "page")
            for identifier in ids[(page - 1) * 6:page * 6]:
                mini, info, controls = st.columns([1, 4, 2])
                record = by_id[identifier]
                mini.image(thumbnail(record["graph"]), width="stretch")
                info.write(record["topology"]["family"])
                info.code(identifier, language=None)
                controls.button("Inspect", key=prefix + "inspect_" + identifier, on_click=inspect, args=(identifier,))
                controls.button("Remove", key=prefix + "remove_" + identifier, on_click=toggle, args=(identifier,))
        else:
            st.info("Select motifs from the catalogue or inspector.")
    base = config_from_dict(state.get("composer_config", {}))
    a, b, c, d = st.columns(4)
    target = a.number_input("Target questions", min_value=0, step=1, value=base.target, key=prefix + "input_target")
    strategy = b.selectbox("Sampling strategy", STRATEGIES, index=STRATEGIES.index(base.strategy), key=prefix + "input_strategy")
    stratum = c.selectbox("Stratification", STRATA, index=STRATA.index(base.stratum), key=prefix + "input_stratum")
    seed = d.number_input("Seed", step=1, value=base.seed, key=prefix + "input_seed")
    values = asdict(base) | {"target": target, "strategy": strategy, "stratum": stratum, "seed": seed,
                            "family_weights": {}, "pattern_weights": {}, "support_measure": None}
    observed = {}
    if strategy == "custom":
        families = Counter(by_id[i]["topology"]["family"] for i in selected)
        with st.expander("Custom weights", expanded=True):
            for family in sorted(families):
                values["family_weights"][family] = st.number_input(
                    f"Family weight · {family}", min_value=0.0, value=float(base.family_weights.get(family, 1)),
                    key=prefix + "input_family_" + family)
            if selected:
                identifier = st.selectbox("Motif to weight", sorted(selected), key=prefix + "input_weight_id")
                weight = st.number_input("Relative motif weight", min_value=0.0,
                                         value=float(base.pattern_weights.get(identifier, 1)),
                                         key=prefix + "input_weight_" + identifier)
                previous = {i: w for i, w in base.pattern_weights.items() if i in selected}
                if weight != 1 or identifier in previous:
                    previous[identifier] = weight
                values["pattern_weights"] = previous
    if strategy == "support":
        measure = st.selectbox("Comparable exact support", MEASURES,
                               index=MEASURES.index(base.support_measure) if base.support_measure else 0,
                               key=prefix + "input_measure")
        exclude = st.checkbox("Exclude motifs without exact support", value=base.unavailable == "exclude",
                              key=prefix + "input_exclude")
        values.update(support_measure=measure, unavailable="exclude" if exclude else "error")
        observed = {i: obs for i, obs in state.get("composer_observations", {}).items()
                    if i in selected and obs["measure"] == measure}
        observed = observations(state, selected, measure, by_id) | observed
        if selected:
            identifier = st.selectbox("Motif to recount", sorted(selected), key=prefix + "input_recount")
            root = representative_root(by_id[identifier]) if measure == "distinct_centers" else None
            can_recount = measure != "distinct_centers" or root is not None
            if measure == "distinct_centers":
                st.caption("Representative root · " + root if root else "No representative root for this motif.")
            if st.button("Recount exact support", disabled=not state.get("kg") or bool(state.get("job")) or not can_recount):
                state.get("composer_observations", {}).pop(identifier, None)
                recount(identifier, config_from_dict(values).validation_budget, root)
                st.rerun()
    state["composer_config"] = values
    state["composer_observations"] = observed
    try:
        plan = build_plan(catalogue, selection, config_from_dict(values), observed)
    except ValueError as error:
        st.warning(str(error))
        plan = None
    display = plan or build_plan(catalogue, selection, config_from_dict({"target": 0, "stratum": stratum}))
    st.subheader("Structural distributions")
    axes = tuple(display["distributions"])
    axis = st.radio("Compare by", axes, horizontal=True, key=prefix + "axis")
    rows = distribution_rows(display["distributions"][axis], target)
    if not plan:
        for row in rows:
            for column in ("Requested", "Requested %", "Allocated", "Allocated %"):
                row.pop(column)
    if rows:
        colors = {"Catalogue %": "#71857e", "Selection %": "#486b60",
                  "Requested %": "#92630b", "Allocated %": "#26685d"}
        st.dataframe(rows, hide_index=True, width="stretch", column_config={
            name: st.column_config.ProgressColumn(name, min_value=0, max_value=100, format="%.2f", color=color)
            for name, color in colors.items() if name in rows[0]
        })
    if plan:
        st.metric("Allocated structural quota", plan["feasibility"]["allocated"])
        st.caption("Known capacity, feasible quota and unmet quota are unknown. Questions generated · 0.")
        if plan["support_excluded"]:
            st.caption(f"Excluded from allocation for unavailable support · {len(plan['support_excluded'])}")
        with st.expander("Quotas by motif"):
            st.dataframe([{"Motif": i, "Family": by_id[i]["topology"]["family"],
                           "Weight": plan["normalized_weights"][i], "Allocated": plan["quotas"][i]}
                          for i in sorted(selected)], hide_index=True, width="stretch")
        st.download_button("Export generation plan JSON", json.dumps(plan, indent=2),
                           "generation-plan.json", mime="application/json")

    st.divider()
    render_capacity(catalogue, state, prefix)
    verified_job = render_verified(catalogue, state, prefix)
    render_dataset_export(state, prefix, verified_job)

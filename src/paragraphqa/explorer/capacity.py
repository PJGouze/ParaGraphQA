"""Capacity-aware formal benchmark controls for the Dataset Composer."""

from collections import Counter
from fractions import Fraction
import json

import streamlit as st

from ..sampling import allocate_quotas, records
from ..sampling.capacity_composer import compose, configuration, prepare_templates

DEFAULT_BUDGET = {"templates": 12, "tuples": 520, "instances_per_template": 8, "discovery_states": 7500,
                  "evidence_states": 5500, "evidence_bindings": 48, "export_bytes": 12000000}
CARDS = {
    "M08": ("Effective diversity", "Labelled instances", "Alphabet-dependent Hill numbers."),
    "M14": ("Formal coverage", "Distinct keys in the declared universe", "Coverage is relative to that universe."),
    "M15": ("Quota discrepancy and fulfilment", "Output size for TV; requested quotas for fulfilment",
            "Family deficits and completeness depend on capacity scope."),
    "M16": ("Reference discrepancy", "Output size with normalized reference masses",
            "The reference here is the motif catalogue by family."),
    "M17": ("Formal and portable capacity", "Counts per traversal, without a ratio denominator",
            "Raw tuples and the symmetry quotient use different units."),
    "M18": ("Witness multiplicity and joint validity", "Decidable exported annotated witnesses for the pass rate",
            "Search and export completeness are independent."),
    "M20": ("Stage survival and failure", "Entrants in the same stage and unit",
            "One-to-many expansions require separate counts."),
}


def run(kg, catalogue, templates, config):
    return compose(kg, catalogue, templates, config)


def render(catalogue, state, prefix):
    st.subheader("Generation objectives")
    st.caption("Formal benchmarks use the selected motifs and their effective constraints. Historical structural plans remain available above.")
    base = state.get("composer_capacity_config", {"schema_version": "0.1.0", "target": 1000,
                    "policy": "deficit", "seed": 12, "family_weights": {}, "budget": DEFAULT_BUDGET})
    upload = st.file_uploader("Capacity objectives JSON", type="json", key=prefix + "capacity_upload")
    if st.button("Import capacity objectives", disabled=upload is None, key=prefix + "capacity_import"):
        try:
            state["composer_capacity_config"] = configuration(json.loads(upload.getvalue()))
            state["composition_epoch"] = state.get("composition_epoch", 0) + 1
            st.rerun()
        except (ValueError, TypeError, KeyError, ZeroDivisionError) as error:
            st.error(str(error))
    target_col, policy_col, seed_col = st.columns(3)
    target = target_col.number_input("Formal instance target", min_value=0, value=base["target"], key=prefix + "cap_target")
    policy = policy_col.selectbox("Exploration policy", ("deficit", "unguided"),
                                 index=("deficit", "unguided").index(base["policy"]), key=prefix + "cap_policy")
    seed = seed_col.number_input("Exploration seed", value=base["seed"], step=1, key=prefix + "cap_seed")
    available = records(catalogue)
    families = sorted(set(base["family_weights"]) | {row["topology"]["family"] for row in available.values()})
    weights, budget = {}, {}
    with st.expander("Family weights and exploration budgets"):
        columns = st.columns(3)
        for index, family in enumerate(families):
            weights[family] = columns[index % 3].text_input(
                f"Formal family weight · {family}", str(base["family_weights"].get(family, 1)),
                key=prefix + "cap_weight_" + family)
        for index, (field, default) in enumerate(DEFAULT_BUDGET.items()):
            budget[field] = columns[index % 3].number_input(
                field.replace("_", " ").capitalize(), min_value=0 if field in ("templates", "export_bytes") else 1,
                value=base["budget"].get(field, default), key=prefix + "cap_budget_" + field)
    try:
        config = configuration({"schema_version": "0.1.0", "target": target, "seed": seed, "policy": policy,
                                "family_weights": weights, "budget": budget})
    except (ValueError, TypeError, ZeroDivisionError) as error:
        st.warning(str(error))
        config = None
    if config:
        fractions = {key: Fraction(value) for key, value in config["family_weights"].items()}
        quotas = allocate_quotas(fractions, target)
        st.dataframe([{"Family": name, "Target share": str(weight / sum(fractions.values())), "Requested": quotas[name]}
                      for name, weight in fractions.items()], hide_index=True)
        st.download_button("Export capacity objectives JSON", json.dumps(config, indent=2),
                           "capacity-objectives.json", mime="application/json", key=prefix + "cap_export")
    if st.button("Explore formal capacity", disabled=not (config and state.get("kg") and state["selection"]),
                 key=prefix + "cap_run"):
        try:
            with st.spinner("Preparing ranked templates and exploring formal capacity…"):
                templates = prepare_templates(catalogue, state["selection"], config["seed"])
                state["composer_capacity_result"] = run(state["kg"], catalogue, templates, config)
                state["composer_capacity_scope"] = templates.document
        except (ValueError, TypeError, KeyError) as error:
            st.error(str(error))
    result = state.get("composer_capacity_result")
    st.subheader("Capacity assessment")
    if result is None:
        st.info("Before exploration, capacity is indeterminate. The requested quotas above are planning objectives.")
    else:
        st.caption("Measured after exploration for the recorded configuration and template scope.")
        st.caption(f"Remaining budget · {result['budget_remaining']['templates']} template traversals, "
                   f"{result['budget_remaining']['export_bytes']:,} archive bytes")
        capacity = result["capacity"]
        st.dataframe([{
            "Family": key, "Requested quota": value["requested"], "Observed capacity": value["observed"],
            "Completeness": value["status"].replace("_", " "),
            "Deficit in known pool": value["deficit_in_known_population"],
            "Further capacity": "Indeterminate" if value["additional_capacity"] is None else "0 in scope",
        } for key, value in capacity.items()], hide_index=True)
        with st.expander("Traversal and admission diagnostics"):
            st.dataframe([{
                "Family": key, "Templates in scope": value["templates_available"],
                "Traversed": value["templates_traversed"], "No solution (exact)": value["exact_no_solution_traversals"],
                "Rejected at admission": value["exported_rejections"],
                "Unresolved candidates": value["unresolved_exported_candidates"],
                "Status reason": value["reason"].replace("_", " "),
            } for key, value in capacity.items()], hide_index=True)
        st.download_button("Export measured composition JSON", json.dumps(result),
                           "composition-report.json", mime="application/json", key=prefix + "cap_result")
        st.download_button("Export explored template catalogue JSON", json.dumps(state["composer_capacity_scope"]),
                           "template-catalogue.json", mime="application/json", key=prefix + "cap_scope")
    st.subheader("Benchmark evaluation")
    if result is None:
        st.info("Explore formal capacity to measure the benchmark.")
        return
    report = result["evaluation"]
    target_shares = report["distributions"]["target"]["value"]
    produced = report["distributions"]["produced"]["value"]
    admitted = Counter(result["admitted_distribution"])
    st.dataframe([{"Family": key, "Target share": target_shares.get(key, "0"),
                   "Selected": produced.get(key, 0), "Admitted pool": admitted[key]}
                  for key in sorted(target_shares.keys() | produced.keys() | admitted.keys())], hide_index=True)
    for key, (name, denominator, limit) in CARDS.items():
        metric = report["metrics"][key]
        with st.expander(f"{key} · {name} · {metric['status']}"):
            st.write(f"Denominator · {denominator}")
            st.write(limit)
            st.json(metric, expanded=False)

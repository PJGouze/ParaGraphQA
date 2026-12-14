"""Language-stage and review controls for a verified Composer selection."""
import json

import streamlit as st

from ..sampling.capacity_composer import fingerprint
from ..verbalisation.pipeline import MODES, PipelineConfig
from ..verbalisation.workflow import apply_review, backend_from_dict, generate, references, template_index, vocabulary_for


def render(kg, selection, catalogue, state, prefix):
    with st.expander("Question generation and review"):
        return _panel(kg, selection, catalogue, state, prefix + "language_")


def _panel(kg, selection, catalogue, state, prefix):
    mode = st.selectbox("Question validation mode", MODES, key=prefix+"mode")
    backend = st.text_input("Backend JSON", value='{"kind":"controlled"}', key=prefix+"backend",
                            help="Use a cached local Ollama model by setting kind to ollama and providing model.")
    attempts = st.number_input("Attempts per formulation", min_value=1, value=2, key=prefix+"attempts")
    variants = selection["request"]["formulations_per_instance"]
    lexical_text = st.text_area("Lexical configuration JSON (optional)", key=prefix+"lexical",
                                help="Use inline dictionary entries or RDF annotation properties.")
    identity = fingerprint([kg.metadata["graph_sha256"], selection["selected"], catalogue.document["templates"],
                            mode, variants, attempts, backend, lexical_text])
    try:
        lexical = json.loads(lexical_text) if lexical_text.strip() else None
        index = template_index([catalogue.document])
        if st.button("Generate and validate questions", disabled=not variants, key=prefix+"run"):
            state[prefix+"report"] = generate(kg, selection, index, PipelineConfig(mode, variants, attempts),
                                               backend_from_dict(json.loads(backend)), measure=True, lexical=lexical)
            state[prefix+"scope"] = identity
        if state.get(prefix+"scope") != identity:
            return
        report = state[prefix+"report"]
        st.json(report["distribution"], expanded=False)
        st.json(report["human"], expanded=False)
        queue = {candidate["id"]: (row, candidate) for row in report["reports"]
                 for candidate in row["candidates"] if candidate["status"] == "pending"}
        if queue:
            variant_id = st.selectbox("Pending formulation", list(queue), key=prefix+"variant")
            row, item = queue[variant_id]
            st.write(item["text"])
            role = st.selectbox("Review role", ("annotator", "adjudicator"), key=prefix+"role")
            reviewer = st.text_input("Reviewer ID", key=prefix+"reviewer")
            if role == "annotator":
                natural_key = prefix + "natural:" + fingerprint([variant_id, reviewer])
                if natural_key not in state:
                    natural = st.slider("Naturalness", 1, 5, 3, key=prefix+"natural")
                    if st.button("Record naturalness before showing contract", disabled=not reviewer.strip(),
                                 key=prefix+"seal_natural"):
                        state[natural_key] = natural
                        st.rerun()
                    return
                natural = state[natural_key]
                st.json(row["frame"], expanded=False)
                fidelity = st.slider("Semantic fidelity", 1, 5, 3, key=prefix+"fidelity")
            else:
                natural = fidelity = None
                st.json(row["frame"], expanded=False)
            choices = ("accept", "reject", "undetermined") + (("correct",) if role == "adjudicator" else ())
            decision = st.selectbox("Review decision", choices, key=prefix+"decision")
            corrected = st.text_area("Corrected wording", key=prefix+"corrected") if decision == "correct" else ""
            seconds = st.number_input("Active seconds for review or adjudication", min_value=0.0, key=prefix+"seconds")
            correction = st.number_input("Active correction seconds", min_value=0.0, key=prefix+"correction") if corrected else 0
            if st.button("Record independent review", disabled=not reviewer.strip(), key=prefix+"submit"):
                event = {"instance_id": row["lineage"]["instance_id"], "variant_id": variant_id,
                         "reviewer": reviewer, "role": role, "decision": decision,
                         "naturalness": natural, "semantic_fidelity": fidelity,
                         "review_seconds": seconds if role == "annotator" else 0,
                         "adjudication_seconds": seconds if role == "adjudicator" else 0,
                         "correction_seconds": correction, "corrected_text": corrected}
                state[prefix+"report"] = apply_review(report, event, references(selection), index,
                                                      vocabulary_for(kg.graph, lexical=lexical))
                st.rerun()
        st.download_button("Download questions and review trail", json.dumps(report, ensure_ascii=False),
                           "question-validation.json", mime="application/json", key=prefix+"export")
        return report
    except (ValueError, KeyError, TypeError) as error:
        st.error(str(error))

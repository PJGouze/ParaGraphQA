"""Context and dataset export panel backed by the local construction API."""
from hashlib import sha256
from io import BytesIO
import json
from zipfile import ZIP_DEFLATED, ZipFile

import streamlit as st

from ..dataset import FORMATS, POLICIES, STRATEGIES, TOPOLOGIES, compose
from ..sampling.capacity_composer import fingerprint


def render(state, prefix, verified_job=None):
    with st.expander("Exploration dataset export"):
        composition = None
        current = verified_job is not None and st.radio(
            "Dataset source", ("Current verified composition", "Upload a job"),
            key=prefix + "dataset_source") == "Current verified composition"
        if current:
            job, composition = verified_job
            st.caption(f"{len(job)} selected references from the current composition")
        else:
            upload = st.file_uploader("Verified references and linguistic reports (job JSON)",
                                      type="json", key=prefix + "dataset_job")
            job = upload.getvalue() if upload is not None else None
        sizes = st.text_input("Context sizes (comma-separated, blank for absent Gq)", "32,112", key=prefix + "dataset_sizes")
        weights = st.text_input("Strategy weights (JSON)", json.dumps(dict.fromkeys(STRATEGIES, 1)),
                                key=prefix + "dataset_weights")
        depth = st.number_input("Neighborhood depth", min_value=0, value=1, key=prefix + "dataset_depth")
        fraction = st.number_input("Minimum distractor fraction", min_value=0.0, max_value=0.99,
                                   value=0.0, step=0.05, key=prefix + "dataset_fraction")
        seed = st.number_input("Dataset seed", value=14, step=1, key=prefix + "dataset_seed")
        formats = st.multiselect("Dataset formats", FORMATS, default=["jsonl"], key=prefix + "dataset_formats")
        policy = st.selectbox("Partition policy", ("None", *POLICIES), key=prefix + "dataset_policy")
        split = None
        partition_settings = None
        if policy != "None":
            sizes_json = st.text_input("Partition sizes in records (JSON)", "{}", key=prefix + "dataset_split_sizes")
            topology = st.selectbox("Topology level", TOPOLOGIES, key=prefix + "dataset_topology") if policy == "E" else TOPOLOGIES[0]
            robust = policy == "A" and st.checkbox("Linguistic robustness experiment", key=prefix + "dataset_robust")
            exact = st.checkbox("Require exact partition sizes", value=True, key=prefix + "dataset_exact")
            additional = st.text_input("Additional disjoint dimensions (comma-separated)", key=prefix + "dataset_additional")
            partition_settings = [sizes_json, topology, robust, exact, additional]
        cache_key = prefix + "dataset_bundle"
        scope_key = cache_key + "_scope"
        kg = state.get("kg")
        scope = fingerprint([kg.metadata["graph_sha256"] if kg is not None else None,
                             job if current or job is None else sha256(job).hexdigest(), composition,
                             sizes, weights, depth, fraction, seed, formats, policy, partition_settings])
        if scope != state.get(scope_key):
            state.pop(cache_key, None)
        if st.button("Build and check dataset", disabled=job is None or state.get("kg") is None,
                     key=prefix + "dataset_build"):
            state.pop(cache_key, None)
            try:
                if policy != "None":
                    split = {"sizes": json.loads(sizes_json), "strategy": policy, "topology": topology,
                             "linguistic_robustness": robust, "exact": exact, "seed": seed,
                             "additional": [x.strip() for x in additional.split(",") if x.strip()]}
                config = {"contexts": {"sizes": [int(v) for v in sizes.split(",") if v.strip()],
                                       "weights": json.loads(weights), "depth": depth,
                                       "min_distractor_fraction": fraction, "seed": seed},
                          "formats": formats, "split": split}
                files, report = compose(kg, job if current else json.loads(job), config)
                manifest = json.loads(files["manifest.json"])
                if composition is not None:
                    metadata = (json.dumps(composition, ensure_ascii=False, sort_keys=True) + "\n").encode()
                    files["composition.json"] = metadata
                    manifest["files"]["composition.json"] = {"bytes": len(metadata),
                                                              "sha256": sha256(metadata).hexdigest()}
                    files["manifest.json"] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
                buffer = BytesIO()
                with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
                    for name, data in files.items():
                        archive.writestr(name, data)
                state[cache_key] = buffer.getvalue(), report, manifest
                state[scope_key] = scope
            except (ValueError, KeyError, TypeError, TimeoutError) as error:
                st.error(str(error))
        if cache_key in state:
            data, report, manifest = state[cache_key]
            st.metric("Dataset records", manifest["records"])
            if report:
                st.json({key: report[key] for key in ("status", "distributions", "deficits", "unassigned")})
            st.download_button("Download local dataset bundle", data, "kgqa-dataset.zip", mime="application/zip",
                               key=prefix + "dataset_download")

# CLI, Python API and Explorer

Use `paragraphqa COMMAND --help` to see the arguments implemented by the installed version.

| Workflow | Interface |
| --- | --- |
| Load, discover, inspect and recount | `extract`, `inspect`, `validate` |
| Build a structural plan and enumerate templates | `sample`, `templates` |
| Construct references and inspect bounded capacity | `reference`, `profile-capacity` |
| Allocate a verified population | `compose-verified` |
| Validate controlled language and record review | `validate-questions`, `review-questions` |
| Export and check serialized records | `dataset-build`, `dataset-validate` |
| Score annotated predictions | `evaluate` |
| Seal, qualify and resume | `python -m paragraphqa.dataset.resume --help` |
| Inspect and compose interactively | `explore` with the optional Explorer dependencies |

The resume module exposes `seal-population`, `qualify`, `compose-first` and `validate-first`. A resume command checks the snapshot, catalogue and template lineage. Validate-first can consume an existing admission seal. The standalone stratified and preloaded scripts are part of the separately staged synthetic demonstrator.

```python
from paragraphqa import ExtractionConfig, extract_patterns, load_kg

kg = load_kg("GRAPH.ttl", canonicalization="legacy")
catalogue = extract_patterns(kg, ExtractionConfig(seed=42))
print(kg.metadata["graph_sha256"])
print(catalogue.document["statistics"])
```

Native composable functions include `paragraphqa.sampling.controlled_composer.compose_verified`, `paragraphqa.dataset.build_records` and `paragraphqa.dataset.resume.reconcile`. The separately staged synthetic tutorial illustrates input documents and workflow. Set the same canonicalization mode at every supported CLI stage. The default `legacy` preserves historical identifiers. Explicit `component` is available on graph-loading commands where documented by command help. The modes use distinct fingerprint spaces.

With approved Explorer dependencies, start a local session and open the loopback address reported by Streamlit.

```bash
paragraphqa explore --kg GRAPH.ttl --catalogue CATALOGUE.json --port 8501
```

Use the Explorer to inspect pattern structure, support and evidence, and to work with the Dataset Composer. Retain generated configuration and manifest files to reproduce interactive work with the CLI.

In Explorer, load a local graph, extract or load a matching catalogue, select a contract and inspect its support and evidence. In Dataset Composer, set the requested capacity and quotas, review feasibility and deficits, then contextualize and export the current design. Confirm whether the download is the evaluation or supervision view. See [dataset semantics](DATASET-SEMANTICS.md#capacity-and-composition) for the distinction between capacity, feasibility and achieved quotas.

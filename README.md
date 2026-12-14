# ParaGraphQA: A Framework for Parameterized Generation of Explainable KGQA Datasets

ParaGraphQA discovers structural patterns in local RDF snapshots, constructs verified question–answer references, and composes explainable benchmark datasets under explicit capacity and quota constraints. A benchmark can include both an evidence graph for supervision and a larger context graph for evaluation.

Version 0.1.9 passed local technical qualification on Linux x86-64 with CPython 3.12.3. The default controlled English backend operates locally without an LLM.

1. Choose a core or Explorer environment in the [installation guide](docs/INSTALLATION.md).
2. Run `paragraphqa --help` and try bounded extraction with a local RDF graph you are entitled to use.

   ```bash
   paragraphqa extract --kg GRAPH.ttl --format turtle --output catalogue.json
   ```

3. Use the [CLI, Python API and Explorer guide](docs/INTERFACES.md) to inspect patterns and compose references. See [dataset and evidence semantics](docs/DATASET-SEMANTICS.md) for interpretation and [D01–D09](docs/DATASET-METRICS.md) for profiling.
4. See [reproducibility](REPRODUCIBILITY.md) for the synthetic walkthrough, figure rendering and the inputs needed for full experimental replay.

The software is licensed under Apache-2.0. Original documentation, synthetic data, aggregate results and figures are licensed under CC BY 4.0. See [licensing](LICENSING.md) and [third-party notices](NOTICE).

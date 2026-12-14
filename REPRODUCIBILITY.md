# Reproducibility

## Software functionality

Use ParaGraphQA 0.1.9 and the appropriate [complete release lock](docs/INSTALLATION.md#reproduce-the-hash-locked-environment). On Linux x86-64 with CPython 3.12.3, the frozen wheel passed 43 tests, matched the synthetic tutorial's expected summary and passed the qualified Explorer interactions. This was local technical qualification. External-user validation remains pending.

If the synthetic companion is supplied, use its `TUTORIAL.md` and `demonstrator/` in a fresh directory outside any source checkout. The walkthrough uses a five-triple graph, bounded capacity checks, feasible and infeasible designs, native export and separate answer and evidence checks. Compare the summary byte for byte with the supplied fixture. Compare timing, process memory and timing-dependent seals separately. Linux process controls are needed by the worker.

## Manuscript figures from aggregate results

If the aggregate companion is supplied, follow its README and run `python3 -B scripts/plot.py` from a disposable copy. The script consumes the included figure data and frozen normalization and rewrites the figures in that copy. The render stack uses librsvg, Cairo, Poppler and DejaVu Sans. Compare figure data and axis semantics, D08 bounds and missing values, the D09 stratum and the SVG output. PDF metadata and rendering can depend on the environment. This workflow starts from aggregate results and needs neither KG snapshots nor model access.

## Full experimental reproduction

The reported experiments used ParaGraphQA 0.1.8. Full replay needs independently authorized access to the exact historical graphs and any ontology, lexical and population inputs, permitted references, frozen configurations, budgets and source provenance. Published protocols and aggregate tables can support auditing without those inputs. Access and redistribution for external datasets are subject to their own terms and approvals.

Keep canonicalization consistent across graph identity, catalogues and seals. Preserve distinct denominators for references, formulations and context records. Use the requested 100-triple stratum for the main D09 figures and the 30-triple stratum for supplementary analysis. Report effective context size and D08 unknowns. The OntoOmicsKG evidence concerns measured scalability stages with bounded processing and timeout evidence. The software qualification supplies no evidence of completed OntoOmicsKG dataset generation or independent linguistic quality validation.

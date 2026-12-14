# Reproducible synthetic tutorial

Use the installed, hash-verified 0.1.9 wheel on Linux. From the documentation root, run the supplied five-triple example into a fresh output directory.

```bash
python -B demonstrator/run.py demo-output
paragraphqa dataset-validate demo-output/balanced/dataset/supervision.jsonl --format jsonl
paragraphqa dataset-validate demo-output/balanced/dataset/evaluation.jsonl --format jsonl --evaluation
```

Use an activated core environment on Linux. Start in the directory containing this tutorial and `demonstrator/`. The runner checks the generated `summary.json` against `demonstrator/expected-summary.json`. Qualification 17-H.4 reproduced that expected summary with 0.1.9 and a launcher adapted solely at the version guard. Retain unexpected output and record the environment before investigating.

| Step | Artifact and check |
| --- | --- |
| Discover and inspect | Read `catalogue.json` and `pattern.json`. Bounded discovery records truncation and witness information. |
| Stratify contracts | Read `exploration/exploration.json` for one-arc strata and unary or binary projections. |
| Verify and seal | Inspect `profiled/execution.json`, `population/` and `admission/`. The Linux worker uses the inherited snapshot and bounded verification. |
| Compose under quotas | Compare `balanced/` and `balanced-reused/`. The first composes before verbalization. The second selects from the admitted population and reuses accepted wording. Both request one unary and one binary reference. |
| Change constraints | `binary-only/` requests two binary references. `infeasible/` records the deficit for the unmodified request for 100. |
| Inspect contexts | Each feasible design expects two references, two formulations and six records across requested sizes 1, 3 and 10. The five-triple source cannot supply ten triples. Inspect the requested and effective sizes and deficit. |
| Check evidence | A correct answer with half of Ga has triple recall and supported-tuple recall 0.5 and fails sufficiency. Full Ga supports all reference tuples even with a wrong predicted answer set. |

The supplied `resume-*.json` files carry the seed, quotas and context configuration. To explore alternate settings, copy those configuration files and use the underlying recipe commands shown in the runner. Keep outputs, snapshot identifiers and seals together. Time, memory and timing-bearing seal bytes may vary. The walkthrough uses legacy canonicalization to preserve historical identity. A component-mode workflow requires coherent catalogues and seals generated in that mode.

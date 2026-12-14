# Frozen intrinsic dataset profiling protocol · 20-A.4

**10 December 2026 · ParaGraphQA 0.1.7 · Before real-KG experimentation**

Use the qualified 20-A.3 profiler and native supervision exports. Freeze the population policy, input snapshots, lexical configuration, context condition and D08 execution mode, seed and budgets before profiling. Record provenance and coverage alongside results. Distinct formal references are identified by snapshot and instance ID. Formulations and context variants retain their own identities.

| Axis | Raw metric and counting unit | Frozen display parameters |
| --- | --- | --- |
| D01 | Mean relational arc count per reference, with type atoms and guards excluded from the arc count. | offset 0, scale 4 |
| D02 | Hill order 1 effective number of semantic patterns from reference frequencies. | offset 1, scale 15 |
| D03 | Hill order 1 effective number of version-2 directed canonical topologies from reference frequencies. | offset 1, scale 15 |
| D04 | Mean count of distinct RDF answer tuples per reference, with projection order and tuple correlations preserved. | offset 0, scale 16 |
| D05 | Mean projection arity per reference, including verified empty results. | offset 1, scale 2 |
| D06 | Mean number of distinct triples in exhaustive Ga per reference. | offset 0, scale 32 |
| D07 | Fraction of eligible post-lexicalization frame entries with more than one candidate in the original role-aware inverse lexical index. Count entries per accepted formulation. | identity |
| D08 | Macro-averaged necessity of admissible single-constraint deletions, using complete answer sets on the declared snapshot and the original projection. | identity |
| D09 | Mean fraction of actual context triples outside Ga, per reference-context variant in the explicitly selected stratum. | identity |

D07 depends on the original snapshot, ontology and effective lexical configuration. The controlled lexicalization can disambiguate a surface that had several candidates before qualification. The diagnostic on unqualified aliases has its own denominator. With absent lexical lineage or no eligible mentions, report the coverage and leave an undefined rate null. Interpret D07 within the population of accepted formulations and their eligible lexical entries.

D08 covers admissible relation-arc, explicit type and guard deletions, including guards added at the contract level. The profiler retains parameters, variable roles, remaining constraints and projection semantics. The primary point is the mean of per-reference changed-deletion fractions among references with a decided deletion. The micro point pools decided deletions. The result is **complete** when all eligible deletions are decided. With both decided and unknown deletions, the point is **conditional on decided work**. With eligible deletions and no decided work, report **bounds only**. With no eligible deletion, report **undefined**. This rule also applies to execution labelled exhaustive when a budget or failure leaves unknowns.

For a reference with `A` admissible deletions, `C` changes and `U` unknowns, its identification interval is `[C/A, (C+U)/A]`. Macro bounds average those intervals across references with at least one admissible deletion, including entirely unknown references. Micro bounds use pooled counts. Keep both sets of bounds, deletion and reference eligibility counts, decided counts and coverage. Unsampled work contributes to unknowns. A conditional point can fall outside the macro bounds because the point and the bounds use different reference denominators. The intervals describe uncertainty about unobserved deletions.

D09 uses actual size. The comparison input must name one exact stratum key per dataset, even if a report has only one stratum. Require the same configuration, context mode, requested size and index across datasets in a figure. The profiler must explicitly declare full-source context for that condition. A missing or empty context can yield an undefined rate. Select a stratum present in each report and preserve its nulls.

## Reporting and reproducible plotting

Publish raw and normalized values together and retain denominators and undefined states. For D01–D06 use `z/(z+scale)` with `z=max(0, raw-offset)`. D07–D09 are already ratios. The scales and offsets are frozen in `normalization.json` and inherited from 20-A.3. Apply the same file to all three series and record its hash. The plotter ignores display values already present in profiler outputs and transforms the raw values directly. A large finite raw value can round to 1 in floating-point arithmetic. Keep its raw value in the comparison table.

The SVG draws gaps at undefined axes. Conditional D08 points use hollow markers disconnected from the profile line. A dashed radial segment shows the macro bounds for conditional and bounds-only estimates. The JSON table gives both macro and micro bounds. Larger radii describe larger metric values under the frozen scale. The output contains no composite score or radar area.

From this directory, run the standard-library Python plotter with the included synthetic comparison and a new output directory.

    python3 -B plot_radar.py synthetic-comparison.json reproduced
    python3 -B test_plot_radar.py

For another comparison, supply a JSON file with exactly three entries under `datasets`, each with `label`, `report` (relative to that JSON file) and `d09_stratum` (the `key` from the chosen profiler stratum). The output contains `comparison.svg` and `comparison.json`. Inspect the JSON alongside the SVG for raw counts, values and uncertainty.

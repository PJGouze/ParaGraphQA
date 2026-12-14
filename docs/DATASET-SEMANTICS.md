# Dataset and evaluation semantics

Each distinct formal reference is scoped to an RDF snapshot and an instantiated query. The supervision view contains question text, role-labelled input bindings (Eq), distinct answer tuples (Ea), the exhaustive answer graph (Ga), and lineage and validation metadata. Ea preserves the declared order of columns and correlations between RDF terms. Term serialization preserves IRIs, blank nodes, datatype and language. Blank-node identities are local to the canonical snapshot.

Ga is the union of triples from all verified witnesses for the supported query on that snapshot. One witness or a partial graph can establish a lower bound. An incomplete or interrupted run has an explicit non-exact status. A verified empty result requires its own completeness checks. The supported formal fragment is positive conjunctive RDF patterns with fixed predicates and supported type atoms and guards. General SPARQL operators, arbitrary entailment, remote stores and unsupported query constructs require separate qualification.

The evaluation view retains the question, input bindings, snapshot and optional context Gq. It withholds Ea, Ga and supervision metadata. Dataset records can be serialized in the native formats exposed by `paragraphqa dataset-validate --help`. The wheel includes `paragraphqa/dataset/schema.json`. Validate both views and use native reconciliation to check ordered answer and evidence lineage. Schema validation alone does not establish evidence completeness, linguistic fidelity or context validity.

## Capacity and composition

A verified population is input to the native solver. Distribution buckets impose counts on supported features, and a single request can apply several marginal constraints. The observed joint distribution can vary within those margins. Profile status, native solver feasibility and an independently derived capacity bound answer different questions. A timeout or incomplete pool can leave global feasibility indeterminate. Keep the requested quotas and the recorded deficits. An alternative allocation needs explicit approval.

Compose-first estimates formal capacity before linguistic validation. Validate-first selects from accepted formulations and can reuse a sealed admission report. Preserve failed, incomplete and unsupported results as separate status categories. References, accepted formulations and context records have different denominators.

## Contexts and metrics

Gq augments Ga with snapshot triples and is checked for evidence containment, source membership and preserved answers. The supported distractor strategies are random, neighbourhood, semantic and join. With multiple requested sizes the native builder makes nested variants. Requested sizes can be exceeded to preserve all evidence or missed when the pool runs out. Use actual effective sizes for context metrics.

Answer correctness and evidence sufficiency are separate. Triple overlap measures agreement with Ga, whereas supported-tuple recall and semantic sufficiency ask what the supplied evidence supports under the supported query. Completeness, exact match and overlap can disagree.

For answer and evidence overlap, compute precision and recall on ordered RDF tuples and distinct triples separately. Report undefined denominators and keep abstentions and incomplete records distinct. On a source-valid evidence subgraph, rerun the same query. Supported-tuple recall is the fraction of reference tuples recovered by that execution. Semantic sufficiency requires recovering exactly the reference answers. Exhaustiveness requires containing all of Ga. Alternative witnesses can make a subgraph sufficient even when it omits some triples of Ga.

See [D01–D09](DATASET-METRICS.md) for intrinsic metrics, their denominators and the frozen display normalization.

## Known limitations

Candidate discovery is bounded and does not certify coverage of all motifs. Some preprocessing work can occur outside the discovery-operation counter. Exact evidence reconstruction and context construction may be expensive or interrupted by limits. A finite verified population gives evidence about that population. Vocabulary ambiguity, unsupported lexical forms and potential disclosure can affect admission. RDF graph fingerprints and sealed artefacts depend on canonicalization mode. Component-mode search is bounded and can fail on symmetric components. Platform, interpreter and optional dependencies require independent qualification. Restricted experimental inputs limit independent replay of the full evaluations.

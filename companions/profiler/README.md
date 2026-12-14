# Standalone intrinsic profiler

Use an isolated ParaGraphQA 0.1.8 or 0.1.9 environment. The profiler imports the installed package and the adjacent `preloaded.py`. Use 0.1.8 for historical experimental replay and retain the reported engine version. Set `PARAGRAPHQA_PROFILE_PYTHON` to the path to your reference interpreter and run from any directory.

```bash
PARAGRAPHQA_PROFILE_PYTHON=/path/to/reference/bin/python \
  sh /path/to/profiling/run-profile.sh /path/to/inputs/profile.json /path/to/new-report.json
```

Paths in the JSON are relative to the configuration file. Use a new output filename. A minimal export-only configuration is:

```json
{
  "sources": [
    {"supervision": "export/supervision.jsonl", "manifest": "export/manifest.json"}
  ]
}
```

Use a native supervision export with its manifest. The profiler checks declared hashes, row counts, snapshot identity and canonicalization. Keep the matching context metadata. Set `full_snapshot_context` on a source only for the explicit full-snapshot condition on context-free rows.

For snapshot-dependent checks, add `snapshot` with `path`, `graph_sha256`, the matching `canonicalization` and optional `ontology`. For D07, add `lexical` with the matching `snapshot`, `ontology_sha256` (null when absent), effective `configuration` and canonicalization lineage where applicable. D08 is disabled by default. To reproduce it, pass the frozen execution options in `necessity` and use Linux with fork, procfs and resource limits. Preserve ineligible, unknown and undefined results. See the [frozen protocol](DATASET-PROFILING-PROTOCOL.md) and [result schema](result.schema.json).

Omit the optional `radar` override to retain the built-in frozen display scales and offsets. The companion aggregate plotting script uses its unchanged `scripts/normalization.json` and applies it to raw figure inputs. Keep supervision exports and input-derived identifiers in authorized storage.

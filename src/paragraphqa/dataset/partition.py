"""Group-disjoint partitions and pairwise leakage diagnostics."""
from collections import Counter, defaultdict
from functools import lru_cache
from itertools import combinations
from random import Random
import unicodedata

from ..sampling.capacity_composer import fingerprint

POLICIES = {
    "A": "question", "B": "instance", "C": "template", "D": "pattern",
    "E": "directed_topology",
}
TOPOLOGIES = ("directed_topology", "undirected_topology", "family")
FIELDS = {"instance": "instance_id", "template": "template_id", "pattern": "semantic_pattern_id",
          **{key: key + "_id" for key in TOPOLOGIES}}


def normalize(question):
    return " ".join(unicodedata.normalize("NFKC", question).casefold().split())


def _lineage(meta):
    direct = (meta.get("perturbation") or {}).get("positive_parent_id")
    return {meta["instance_id"], *meta.get("related_parents", ())} | ({direct} if direct else set())


def _keys(row):
    meta = row["metadata"]
    return {
        "question": {normalize(row["q"])}, "formulation": {meta["formulation_id"]},
        **{key: {meta[field]} for key, field in FIELDS.items()},
        "lineage": _lineage(meta),
        "answer_term": {fingerprint([row["snapshot"] if t["kind"] == "bnode" else None, t])
                        for answer in row["Ea"] for t in answer},
        "evidence": {fingerprint([row["snapshot"] if any(t["kind"] == "bnode" for t in triple) else None,
                                 triple]) for triple in row["Ga"]},
        "alias": {normalize(a["label"]) for a in meta["aliases"]["entries"]},
    }


def _mandatory(strategy, topology, linguistic_robustness, additional):
    if strategy not in POLICIES or topology not in TOPOLOGIES:
        raise ValueError("Invalid partition strategy or topology")
    if linguistic_robustness and strategy != "A":
        raise ValueError("Linguistic robustness applies to strategy A")
    mandatory = {"formulation", topology if strategy == "E" else POLICIES[strategy], *additional}
    if not linguistic_robustness:
        mandatory.update(("instance", "lineage"))
    if mandatory - {"question", "formulation", "lineage", *FIELDS}:
        raise ValueError("Unknown disjoint grouping dimension")
    return mandatory


def _components(records, mandatory):
    root = list(range(len(records)))

    def find(i):
        while root[i] != i:
            root[i] = root[root[i]]
            i = root[i]
        return i

    first = {}
    for i, record in enumerate(records):
        for kind, values in _keys(record).items():
            if kind in mandatory:
                for value in values:
                    pair = (kind, value)
                    j = first.setdefault(pair, i)
                    root[find(i)] = find(j)
    groups = defaultdict(list)
    for i, row in enumerate(records):
        groups[find(i)].append(row)
    return list(groups.values())


def _distribution(rows):
    by_instance = {row["metadata"]["instance_id"]: row for row in rows}
    return {
        "records": len(rows),
        "formulations": len({r["metadata"]["formulation_id"] for r in rows}),
        "instances": len(by_instance),
        "answerability": dict(Counter(r["metadata"]["answerability"] for r in by_instance.values())),
        "ga_size": dict(Counter(str(len(r["Ga"])) for r in by_instance.values())),
        **{field: dict(Counter(r["metadata"][key] for r in by_instance.values())) for field, key in FIELDS.items()
           if field != "instance"},
    }


def partition(records, sizes, *, strategy="B", topology="directed_topology", seed=14,
              linguistic_robustness=False, additional=(), exact=True, state_limit=100_000):
    """Allocate whole components. Targets count records including context variants."""
    if (not sizes or any(not isinstance(k, str) or not k or type(n) is not int or n < 0 for k, n in sizes.items())
            or sum(sizes.values()) != len(records) or type(state_limit) is not int or state_limit < 1):
        raise ValueError("Nonnegative partition sizes must sum to the record count")
    mandatory = _mandatory(strategy, topology, linguistic_robustness, additional)
    names = tuple(sorted(sizes))
    groups = _components(sorted(records, key=lambda row: row["id"]), mandatory)
    Random(seed).shuffle(groups)
    groups.sort(key=len, reverse=True)
    grouping = [len(g) for g in groups]
    states = 0

    @lru_cache(maxsize=None)
    def solve(index, remaining):
        nonlocal states
        states += 1
        if states > state_limit:
            raise TimeoutError("partition state limit")
        if index == len(groups):
            return ()
        size = grouping[index]
        tried = set()
        for slot in sorted(range(len(names)), key=lambda i: -remaining[i]):
            capacity = remaining[slot]
            if capacity < size or capacity in tried:
                continue
            tried.add(capacity)
            other = list(remaining)
            other[slot] -= size
            tail = solve(index + 1, tuple(other))
            if tail is not None:
                return (slot, *tail)
        return None

    remaining = [sizes[k] for k in names]
    assignment, status = None, "exact"
    if exact:
        try:
            assignment = solve(0, tuple(remaining))
        except (TimeoutError, RecursionError):
            status = "budget_exhausted"
        else:
            if assignment is None:
                status = "infeasible"
    else:
        allocated = []
        active = [i for i in range(len(names)) if sizes[names[i]] > 0]
        for size in grouping:
            slot = max(active, key=lambda i: (remaining[i] >= size, remaining[i], -i))
            allocated.append(slot)
            remaining[slot] -= size
        assignment = allocated
        status = "approximate" if any(remaining) else "exact"
    parts = {name: [] for name in names}
    if assignment is not None:
        for slot, group in zip(assignment, groups, strict=True):
            parts[names[slot]].extend(group)
    return {
        "status": status, "strategy": strategy, "topology": topology, "seed": seed,
        "linguistic_robustness": linguistic_robustness, "mandatory": sorted(mandatory),
        "component_sizes": grouping, "requested": dict(sizes),
        "partitions": {k: sorted(r["id"] for r in part) for k, part in parts.items()},
        "distributions": {k: _distribution(part) for k, part in parts.items()},
        "population": _distribution(records),
        "deficits": {k: sizes[k] - len(part) for k, part in parts.items()},
        "unassigned": len(records) - sum(map(len, parts.values())),
        "audit": audit(parts, mandatory),
    }


def audit(parts, mandatory=()):
    envelopes, aliases, questions = {}, defaultdict(set), defaultdict(set)
    for name, rows in parts.items():
        envelope = defaultdict(set)
        for row in rows:
            for field, keys in _keys(row).items():
                envelope[field].update(keys)
            meta = row["metadata"]
            contract = fingerprint([meta["template_id"], row["Eq"], row["snapshot"]
                                    if any(t["kind"] == "bnode" for t in row["Eq"].values()) else None])
            questions[normalize(row["q"])].add(contract)
            for entry in meta["aliases"]["entries"]:
                term = entry["term"]
                aliases[normalize(entry["label"])].add(fingerprint(
                    [term, row["snapshot"] if term["kind"] == "bnode" else None]))
        envelopes[name] = envelope
    overlaps = []
    fields = {"question", "formulation", "lineage", "answer_term", "evidence", "alias", *FIELDS}
    for left, right in combinations(sorted(parts), 2):
        metrics = {k: len(envelopes[left][k] & envelopes[right][k]) for k in sorted(fields)}
        overlaps.append({"partitions": [left, right], "overlaps": metrics,
                         "forbidden": {k: v for k, v in metrics.items() if k in mandatory and v}})
    return {"pairs": overlaps,
            "alias_collision_count": sum(len(values) > 1 for values in aliases.values()),
            "question_contract_collision_count": sum(len(values) > 1 for values in questions.values())}

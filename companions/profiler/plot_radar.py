"""Render three ParaGraphQA intrinsic profiles with frozen normalization."""
import argparse
import hashlib
from html import escape
import json
from math import cos, isfinite, pi, sin
from pathlib import Path

AXES = tuple(f"D{i:02}" for i in range(1, 10))
CONFIG = Path(__file__).with_name("normalization.json")
COLORS = ("#126179", "#a23d15", "#6a45a4")
DASHES = ("none", "7 4", "2 4")
LABELS = ("Relation arcs", "Semantic diversity", "Directed topology", "Answer tuples",
          "Projection arity", "Evidence triples", "Lexical ambiguity", "Constraint necessity",
          "Distractor fraction")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def normalize(value, rule):
    if value is None:
        return None
    require(type(value) in (int, float) and isfinite(value) and value >= 0, "Invalid metric value")
    if rule["transform"] == "identity":
        require(value <= 1, "Expected a ratio in [0, 1]")
        return value
    distance = max(0, value - rule["offset"])
    return distance / (distance + rule["scale"])


def necessity(metric):
    eligible, measured, unknown = (metric[k] for k in ("eligible", "measured", "unknown"))
    require(all(type(n) is int and n >= 0 for n in (eligible, measured, unknown))
            and eligible == measured + unknown, "Inconsistent D08 deletion counts")
    macro, micro = metric["macro"], metric["micro"]
    decided, refs = macro["decided_references"], macro["eligible_references"]
    require(type(decided) is int and type(refs) is int and 0 <= decided <= refs <= eligible
            and decided <= measured and (decided > 0) == (measured > 0)
            and (refs > 0) == (eligible > 0) and (unknown > 0 or decided == refs),
            "Inconsistent D08 reference counts")
    require(metric["value"] == macro["value"], "D08 headline must equal macro estimate")
    for group in (macro, micro):
        lower, upper = group["bounds"]
        value = group["value"]
        normalize(value, {"transform": "identity"})
        require((value is None) == (measured == 0), "D08 estimate and decided count disagree")
        if eligible:
            require(lower is not None and upper is not None, "Missing D08 identification bounds")
            low, high = map(lambda v: normalize(v, {"transform": "identity"}), (lower, upper))
            require(low <= high, "Reversed D08 bounds")
            if not unknown:
                require(abs(low - high) <= 1e-12 and abs(value - low) <= 1e-12,
                        "Complete D08 estimates require collapsed bounds")
        else:
            require(lower is None and upper is None, "Undefined D08 must have null bounds")
    status = "undefined" if eligible == 0 else "complete" if unknown == 0 else (
        "conditional" if measured else "bounds_only")
    return {"status": status, "unknown": unknown, "macro": macro, "micro": micro,
            "statuses": metric.get("statuses")}


def series(label, report, stratum_key, config):
    require(report["engine_version"] == config["engine_version"]
            and report["schema_version"] == config["result_schema_version"], "Unsupported profiler version")
    metrics = report["metrics"]
    strata = [s for s in metrics["D09"]["strata"] if s["key"] == stratum_key]
    require(len(strata) == 1, f"{label}: select exactly one existing D09 stratum by key")
    stratum = strata[0]
    context = {k: stratum[k] for k in ("key", "mode", "configuration_sha256", "requested_size", "index")}
    require(context["mode"] == "full_snapshot" or (
        context["mode"] == "explicit" and context["configuration_sha256"] is not None
        and type(context["requested_size"]) is int and type(context["index"]) is int),
        "D09 explicit strata require identified configuration, size and index")
    rows = []
    for axis in AXES:
        metric = stratum if axis == "D09" else metrics[axis]
        raw = metric["value"]
        normalized = normalize(raw, config["axes"][axis])
        row = {"metric": axis, "raw": raw, "normalized": normalized,
               "status": "undefined" if raw is None else "defined",
               "eligible": metric["eligible"], "measured": metric["measured"],
               "coverage": metric["coverage"]}
        if axis == "D07":
            row["unqualified_alias_diagnostic"] = metric["unqualified_alias_diagnostic"]
        elif axis == "D08":
            row.update(necessity(metric))
        elif axis == "D09":
            row["stratum"] = context
            row["effective_sizes"] = metric["effective_sizes"]
        rows.append(row)
    return {"label": label, "context": context, "metrics": rows}


def comparison(spec_path, config_data):
    config = json.loads(config_data)
    spec = json.loads(spec_path.read_bytes())
    require(len(spec["datasets"]) == 3, "Provide exactly three datasets")
    labels = [s["label"] for s in spec["datasets"]]
    require(all(isinstance(label, str) and label.strip() for label in labels)
            and len(set(labels)) == 3, "Use three distinct nonempty labels")
    datasets = []
    for item in spec["datasets"]:
        data = (spec_path.parent / item["report"]).read_bytes()
        result = series(item["label"], json.loads(data), item["d09_stratum"], config)
        datasets.append({**result, "report_sha256": digest(data)})
    require(all(d["context"] == datasets[0]["context"] for d in datasets),
            "Use the same D09 context configuration and stratum across the three datasets")
    return {"schema_version": "1.0.0", "protocol": config["protocol_version"],
            "normalization_sha256": digest(config_data), "normalization": config["axes"],
            "datasets": datasets}


def render(table):
    def point(axis, fraction):
        angle = axis * 2 * pi / len(AXES) - pi / 2
        return 370 + 184 * fraction * cos(angle), 299 + 184 * fraction * sin(angle)

    lines = ['<svg xmlns="http://www.w3.org/2000/svg" width="740" height="690" viewBox="0 0 740 690" role="img" aria-labelledby="title description">',
             '<title id="title">Intrinsic dataset profile comparison</title>',
             '<desc id="description">Nine frozen normalized axes. Hollow markers show conditional D08 estimates and radial segments show identification bounds. Undefined axes leave gaps.</desc>',
             '<rect width="740" height="690" fill="#ffffff"/>',
             '<g font-family="sans-serif" fill="#203044">',
             '<text x="370" y="33" text-anchor="middle" font-size="22">Intrinsic dataset profiles</text>']
    context = table["datasets"][0]["context"]
    selection = ("Full source snapshot" if context["mode"] == "full_snapshot" else
                 f'Context request {context["requested_size"]} · variant index {context["index"]} · '
                 f'configuration {context["configuration_sha256"][:12]}')
    lines.append(f'<text x="370" y="58" text-anchor="middle" font-size="14">{escape(selection)}</text>')
    for fraction in (.25, .5, .75, 1):
        coordinates = " ".join(f"{x:.2f},{y:.2f}" for x, y in (point(i, fraction) for i in range(9)))
        lines.append(f'<polygon points="{coordinates}" fill="none" stroke="#d8e1e9"/>')
        _, y = point(0, fraction)
        lines.append(f'<text x="375" y="{y + 13:.2f}" font-size="10" fill="#536476">{fraction:g}</text>')
    for i, label in enumerate(LABELS):
        x, y = point(i, 1)
        lx, ly = point(i, 1.15)
        anchor = "middle" if i == 0 else "start" if lx > 370 else "end"
        lines.extend([f'<line x1="370" y1="299" x2="{x:.2f}" y2="{y:.2f}" stroke="#c3cfda"/>',
                      f'<text x="{lx:.2f}" y="{ly:.2f}" text-anchor="{anchor}" font-size="12">{AXES[i]} {label}</text>'])

    for j, (dataset, color, dash) in enumerate(zip(table["datasets"], COLORS, DASHES, strict=True)):
        rows = dataset["metrics"]
        label = escape(dataset["label"])
        lines.append(f'<g data-series="{j + 1}"><title>{label}</title>')
        for i, row in enumerate(rows):
            neighbor = (i + 1) % len(rows)
            peer = rows[neighbor]
            if (row["status"] in ("complete", "defined") and peer["status"] in ("complete", "defined")
                    and row["normalized"] is not None and peer["normalized"] is not None):
                x, y = point(i, row["normalized"])
                x2, y2 = point(neighbor, peer["normalized"])
                lines.append(f'<line x1="{x:.2f}" y1="{y:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" stroke="{color}" stroke-width="2" stroke-dasharray="{dash}"/>')
            if row["status"] in ("conditional", "bounds_only"):
                lower, upper = row["macro"]["bounds"]
                x, y = point(i, lower)
                x2, y2 = point(i, upper)
                lines.append(f'<line data-axis="{row["metric"]}" data-status="identification_bounds" x1="{x:.2f}" y1="{y:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" stroke="{color}" stroke-width="4" stroke-dasharray="3 3"><title>{label} D08 bounds [{lower:.4g}, {upper:.4g}]</title></line>')
            if row["normalized"] is not None:
                x, y = point(i, row["normalized"])
                fill = "#fff" if row["status"] == "conditional" else color
                title = f'{label} {row["metric"]} · {row["status"]} · raw {row["raw"]:.5g} · normalized {row["normalized"]:.5g}'
                lines.append(f'<circle data-axis="{row["metric"]}" data-status="{row["status"]}" cx="{x:.2f}" cy="{y:.2f}" r="4" fill="{fill}" stroke="{color}" stroke-width="2"><title>{title}</title></circle>')
        lines.append('</g>')
        y = 550 + j * 24
        d08 = rows[7]
        legend = f'{label} · D08 {d08["status"]}'
        lines.extend([f'<line x1="70" y1="{y}" x2="105" y2="{y}" stroke="{color}" stroke-width="3" stroke-dasharray="{dash}"/>',
                      f'<text x="115" y="{y + 4}" font-size="14">{legend}</text>'])
    lines.extend(['<text x="70" y="635" font-size="13">Hollow marker · conditional D08 point. Dashed radial mark · identification bounds.</text>',
                  '<text x="70" y="656" font-size="13">Missing values leave gaps. Axis values are normalized on the same 0–1 scale.</text>',
                  '</g></svg>'])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("comparison", type=Path, help="Local JSON listing three profiler reports and D09 keys")
    parser.add_argument("output", type=Path, help="New output directory for SVG and JSON")
    args = parser.parse_args()
    table = comparison(args.comparison, CONFIG.read_bytes())
    picture = render(table)
    args.output.mkdir()
    (args.output / "comparison.json").write_text(json.dumps(table, indent=2, allow_nan=False) + "\n")
    (args.output / "comparison.svg").write_text(picture)


if __name__ == "__main__":
    main()

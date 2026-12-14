"""Local Cytoscape views and bounded static previews."""
from collections import Counter, defaultdict
from functools import lru_cache
from importlib.resources import files
from io import BytesIO
import json
from math import atan2, cos, pi, sin


@lru_cache(maxsize=1)
def _asset():
    return files(__package__).joinpath("assets", "cytoscape.min.js").read_text()


def elements(view, *, topology=False, show_types=True):
    edges = [e for e in view["edges"] if e["kind"] == "relation" or show_types and not topology]
    active = {endpoint for e in edges for endpoint in (e["source"], e["target"])}
    degrees = Counter(endpoint for e in edges for endpoint in (e["source"], e["target"]))
    nodes = [{
        "data": {"id": n["id"], "label": str(i + 1) if topology else n["label"][:42],
                 "kind": "variable" if topology else n["term"]["kind"], "detail": n["term"],
                 "shared": n["term"]["kind"] == "variable" and degrees[n["id"]] > 1},
    } for i, n in enumerate(view["nodes"]) if n["id"] in active]
    return nodes + [{"data": {**e, "label": "" if topology else e["label"]}} for e in edges]


def interactive_html(view, *, topology=False, show_types=True):
    # The renderer and its script are trusted. Catalogue data is embedded as escaped JSON data.
    payload = json.dumps(elements(view, topology=topology, show_types=show_types), ensure_ascii=True)
    payload = payload.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    html = files(__package__).joinpath("assets", "graph.html").read_text()
    return html.replace("/* CYTOSCAPE */", _asset()).replace("<!-- ELEMENTS -->", payload)


@lru_cache(maxsize=128)
def _thumbnail(view_json):
    from PIL import Image, ImageDraw

    view = json.loads(view_json)
    nodes = [n["data"] for n in view if "source" not in n["data"]]
    edges = [e["data"] for e in view if "source" in e["data"]]
    image = Image.new("RGB", (340, 126), "#f0f6f4")
    draw = ImageDraw.Draw(image)
    n = len(nodes)
    points = {a["id"]: (170 + 75 * cos(2 * pi * i / n), 63 + 42 * sin(2 * pi * i / n))
              for i, a in enumerate(nodes)}
    pairs = defaultdict(int)
    for e in edges:
        first, last = points[e["source"]], points[e["target"]]
        if first == last:
            x, y = first
            draw.arc((x + 1, y - 17, x + 21, y + 3), 185, 485, fill="#397969", width=2)
            continue
        pair = tuple(sorted((e["source"], e["target"])))
        d = pairs[pair]
        pairs[pair] += 1
        angle = atan2(last[1] - first[1], last[0] - first[0])
        offset = (d * 7 * sin(angle), -d * 7 * cos(angle))
        mid = ((first[0] + last[0]) / 2 + offset[0], (first[1] + last[1]) / 2 + offset[1])
        tip = (last[0] - 8 * cos(angle), last[1] - 8 * sin(angle))
        draw.line((first, mid, tip), fill="#639488", width=2)
        draw.polygon([tip, (tip[0] - 7 * cos(angle - .5), tip[1] - 7 * sin(angle - .5)),
                      (tip[0] - 7 * cos(angle + .5), tip[1] - 7 * sin(angle + .5))], fill="#397969")
    for node in nodes:
        x, y = points[node["id"]]
        draw.ellipse((x-7, y-7, x+7, y+7), fill="#ffffff", outline="#26685d", width=2)
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def thumbnail(view):
    return _thumbnail(json.dumps(elements(view, topology=True), sort_keys=True))

"""Check the frozen comparison using synthetic profiler-result fixtures."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree

import plot_radar as radar

ROOT = Path(__file__).resolve().parent
DATA = radar.CONFIG.read_bytes()
CONFIG = json.loads(DATA)
SPEC = ROOT / "synthetic-comparison.json"
SVG = "{http://www.w3.org/2000/svg}"


def axis(dataset, metric):
    return next(row for row in dataset["metrics"] if row["metric"] == metric)


class RadarTests(unittest.TestCase):
    def setUp(self):
        self.table = radar.comparison(SPEC, DATA)
        self.complete, self.conditional, self.limits = self.table["datasets"]

    def test_same_frozen_transform_and_raw_values(self):
        self.assertEqual(self.table["normalization_sha256"], radar.digest(DATA))
        self.assertEqual(self.table["normalization"], CONFIG["axes"])
        for dataset in self.table["datasets"]:
            self.assertEqual(axis(dataset, "D01")["raw"], 2)
            self.assertAlmostEqual(axis(dataset, "D01")["normalized"], 1/3)
        self.assertAlmostEqual(axis(self.complete, "D09")["normalized"], 56/75)
        self.assertEqual(axis(self.complete, "D07")["normalized"], 0)

    def test_d08_status_bounds_and_visual_separation(self):
        complete = axis(self.complete, "D08")
        conditional = axis(self.conditional, "D08")
        self.assertEqual(complete["status"], "complete")
        self.assertAlmostEqual(complete["raw"], 5/6)
        self.assertEqual(conditional["status"], "conditional")
        self.assertEqual((conditional["eligible"], conditional["measured"], conditional["unknown"]), (7, 2, 5))
        self.assertEqual(conditional["macro"]["bounds"], [.5, 11/12])
        self.assertEqual(conditional["micro"]["bounds"], [1/7, 6/7])
        figure = ElementTree.fromstring(radar.render(self.table))
        circles = [e for e in figure.iter(SVG+"circle") if e.get("data-axis") == "D08"]
        self.assertEqual([e.get("data-status") for e in circles], ["complete", "conditional"])
        self.assertEqual(circles[1].get("fill"), "#fff")
        conditional_group = next(e for e in figure.iter(SVG+"g") if e.get("data-series") == "2")
        self.assertEqual(sum(e.get("data-status") == "identification_bounds" for e in conditional_group), 1)
        self.assertEqual(sum(e.tag == SVG+"line" and e.get("data-status") is None for e in conditional_group), 7)

    def test_undefined_values_and_saturation(self):
        self.assertEqual(axis(self.limits, "D06")["raw"], 10**30)
        self.assertEqual(axis(self.limits, "D06")["normalized"], 1)
        for metric in ("D07", "D08", "D09"):
            row = axis(self.limits, metric)
            self.assertIsNone(row["normalized"])
            self.assertIsNone(row["raw"])
        figure = ElementTree.fromstring(radar.render(self.table))
        limit_group = next(e for e in figure.iter(SVG+"g") if e.get("data-series") == "3")
        self.assertFalse(any(e.get("data-axis") in ("D07","D08","D09") for e in limit_group))

    def test_bounds_without_point_and_inconsistent_d08(self):
        report = json.loads((ROOT / "fixtures/conditional.json").read_bytes())
        d08 = report["metrics"]["D08"]
        d08.update(value=None, measured=0, unknown=7, coverage=0,
                   macro={"value":None,"bounds":[0,1],"eligible_references":2,"decided_references":0},
                   micro={"value":None,"bounds":[0,1]})
        self.assertEqual(radar.necessity(d08)["status"], "bounds_only")
        d08["unknown"] = 0
        with self.assertRaisesRegex(ValueError, "Inconsistent D08 deletion counts"):
            radar.necessity(d08)

    def test_explicit_and_matching_context_required(self):
        report = json.loads((ROOT / "fixtures/complete.json").read_bytes())
        with self.assertRaisesRegex(ValueError, "select exactly one"):
            radar.series("test", report, "unknown", CONFIG)
        original = json.loads(SPEC.read_bytes())
        for item in original["datasets"]:
            item["report"] = str(ROOT / item["report"])
        changed = deepcopy(original)
        changed["datasets"][1]["d09_stratum"] = next(s["key"] for s in report["metrics"]["D09"]["strata"]
                                                     if s["requested_size"] == 3)
        with tempfile.TemporaryDirectory() as tmp:
            spec = Path(tmp) / "comparison.json"
            spec.write_text(json.dumps(changed))
            with self.assertRaisesRegex(ValueError, "same D09 context"):
                radar.comparison(spec, DATA)


if __name__ == "__main__":
    unittest.main()

"""Tests for the tonearm alignment workstation (standard-library unittest)."""
import math
import unittest

import numpy as np

from notchfolio.operations import TOOLS
from notchfolio.reviews import eligibility
from notchfolio.tonearm import (
    HOLE_ROW, TOOTH_ROW, GAUGE_ROWS, alignment_sheet, beta_degrees,
    expected_count, tonearm_alignment,
)
from notchfolio.values import InputError


def measure(sheet_kwargs=None, guarantee="both"):
    frame = alignment_sheet(**(sheet_kwargs or {}))
    report, arrays = tonearm_alignment(frame, {"marker_gap": 60, "guarantee": guarantee})
    return frame, report, arrays


class _Result:
    def __init__(self, report):
        self.report = report
        self.fingerprint = "fingerprint"


class TonearmTests(unittest.TestCase):
    def test_tool_is_registered_in_ring_stock_group(self):
        tool = TOOLS["tonearm-alignment"]
        self.assertEqual(tool.group, "Ring stock")
        self.assertEqual((tool.minimum, tool.maximum), (1, 1))

    def test_bands_and_plate_marks_on_consistent_plate(self):
        frame, report, arrays = measure()
        vocal, strings = report["bands"]
        self.assertEqual((vocal["radius_start_mm"], vocal["radius_end_mm"]), (60.0, 130.0))
        self.assertEqual((strings["radius_start_mm"], strings["radius_end_mm"]), (95.0, 145.0))
        self.assertEqual(report["plate_marks"]["overhang_mm"], 16.6)
        self.assertEqual(report["plate_marks"]["offset_deg"], 22.75)
        self.assertEqual(report["plate_marks"]["mounting_hole"]["centre_x"], 423.0)
        self.assertEqual(report["plate_marks"]["offset_tooth"]["centre_x"], 416.0)
        self.assertEqual(arrays["main"].shape, frame.shape)
        self.assertTrue(np.isfinite(arrays["main"][arrays["support"]]).all())
        self.assertTrue(np.isnan(arrays["main"][~arrays["support"]]).all())

    def test_gauge_counts_and_unsigned_interpretations(self):
        _, report, _ = measure()
        self.assertEqual([row["observed_count"] for row in report["gauge_rules"]], [6, 23])
        self.assertTrue(all(row["matches_plate_count"] for row in report["gauge_rules"]))
        in_slot = [item for item in report["gauge_interpretations"] if item["within_slots"]]
        plate_match = [item for item in report["gauge_interpretations"] if item["matches_plate"]]
        self.assertEqual(len(in_slot), 2)
        self.assertEqual(len(plate_match), 1)
        self.assertLess(abs(plate_match[0]["overhang_mm"] - 16.6), 0.02)
        self.assertLess(abs(plate_match[0]["offset_deg"] - 22.75), 0.02)

    def test_consistent_plate_is_accepted_and_review_eligible(self):
        _, report, arrays = measure()
        self.assertEqual(report["decision"]["status"], "accepted")
        self.assertIs(report["decision"]["usable"], True)
        self.assertEqual(report["statistics"]["joint_mounting_settings"], 9)
        self.assertEqual(report["mounting_options"][0]["hole_x"], 423)
        self.assertEqual(report["mounting_options"][0]["tooth_x"], 416)
        self.assertTrue(eligibility(_Result(report), arrays)["eligible"])

    def test_blocked_gauge_row_holds_and_blocks_review(self):
        _, report, arrays = measure({"blocked_rows": (225,)})
        self.assertIs(report["gauge_rules"][1]["blocked"], True)
        self.assertIsNone(report["gauge_rules"][1]["observed_count"])
        self.assertEqual(report["decision"]["status"], "held")
        self.assertIs(report["decision"]["usable"], False)
        self.assertFalse(eligibility(_Result(report), arrays)["eligible"])

    def test_stray_off_grid_copper_mark_holds(self):
        # x = 343 is one pixel off the 342 + 3k grid and cannot be counted.
        _, report, _ = measure({"stray_marks": ((343, 180),)})
        self.assertEqual(report["gauge_rules"][0]["stray_columns"], [343])
        self.assertEqual(report["gauge_rules"][0]["observed_count"], 6)
        self.assertEqual(report["decision"]["status"], "held")

    def test_miscount_conflicting_with_plate_is_rejected(self):
        _, report, _ = measure({"shift_small": 2})
        self.assertFalse(report["gauge_rules"][0]["matches_plate_count"])
        self.assertEqual(report["decision"]["status"], "rejected")
        self.assertFalse([item for item in report["gauge_interpretations"] if item["matches_plate"]])

    def test_unmountable_readings_are_rejected(self):
        _, report, _ = measure({"shift_small": 20})
        self.assertEqual(report["decision"]["status"], "rejected")

        frame = alignment_sheet(overhang=20.0, offset=24.0)
        other, _ = tonearm_alignment(frame, {"guarantee": "strings"})
        self.assertEqual(other["decision"]["status"], "rejected")
        self.assertTrue(all(not item["within_slots"] for item in other["gauge_interpretations"]))

    def test_guarantee_choice_when_one_band_cannot_be_kept(self):
        frame = alignment_sheet(overhang=14.0, offset=22.0)
        self.assertEqual(tonearm_alignment(frame, {"guarantee": "both"})[0]["decision"]["status"], "held")
        self.assertEqual(tonearm_alignment(frame, {"guarantee": "strings"})[0]["decision"]["status"], "accepted")
        self.assertEqual(tonearm_alignment(frame, {"guarantee": "vocal"})[0]["decision"]["status"], "rejected")

    def test_scale_and_evidence_guards(self):
        frame = alignment_sheet()
        payload = frame.metadata.payload()
        payload["mm_per_pixel"] = 0.5
        wrong_scale = frame.with_measurement(type(frame.metadata)(**payload))
        with self.assertRaises(InputError):
            tonearm_alignment(wrong_scale, {})
        with self.assertRaises(InputError):
            tonearm_alignment(alignment_sheet(omit_green=True), {})

    def test_tracking_geometry_matches_hand_calc(self):
        # Triangle S-P-O from the cosine law: sides L=231.6, r=60, pivot distance 215.
        length = 215.0 + 16.6
        cos_phi = (length ** 2 + 60.0 ** 2 - 215.0 ** 2) / (2 * length * 60.0)
        expected_beta = abs(90.0 - math.degrees(math.acos(cos_phi)))
        self.assertAlmostEqual(beta_degrees(60.0, 16.6), expected_beta, places=9)
        self.assertEqual(expected_count(60.0, 16.6, 22.75)[0], 6)
        self.assertEqual(expected_count(145.0, 16.6, 22.75)[0], 23)
        self.assertEqual((HOLE_ROW, TOOTH_ROW, GAUGE_ROWS), (50, 78, (180, 225)))


if __name__ == "__main__":
    unittest.main()

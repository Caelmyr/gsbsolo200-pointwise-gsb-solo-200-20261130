#!/usr/bin/env python3
"""NotchFolio dual-axis section pair tool: self-test, CLI and fixture builder.

Usage (from /workspace):
  PYTHONPATH=/workspace:/opt/pointwise-env/site-packages \
      python3 scripts/section_pair_tool.py selftest
  python3 scripts/section_pair_tool.py evaluate spec.json [--frame photo.png]
  python3 scripts/section_pair_tool.py verify spec.json --return return.json
  python3 scripts/section_pair_tool.py make-fixture OUT_DIR

The script is a thin driver over notchfolio.dual_scale; it is not part of the
web package and never imports anything from the script's own directory first.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from notchfolio.dual_scale import analyze_order, verify_return  # noqa: E402


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)


# ---------------------------------------------------------------------------
# Deterministic property tests
# ---------------------------------------------------------------------------

def _approx(a, b, tol=1e-6):
    return abs(float(a) - float(b)) <= tol


def selftest() -> int:
    failures: list[str] = []

    def check(name: str, cond: bool, detail: str = "") -> None:
        print(("PASS" if cond else "FAIL"), name, detail)
        if not cond:
            failures.append(f"{name}: {detail}")

    # A: pure-horizontal ruler gives exact sx strip and free sy.
    spec_a = {
        "order_id": "T-A", "scale_domain": [1, 2], "width_gate_mm": 0.10,
        "rulers": [{"id": "R1", "points": [[0, 0], [100, 0]],
                    "length_min_mm": 100.0, "length_max_mm": 110.0,
                    "both_ends_photo": True}],
        "targets": [{"id": "H", "axis": "horizontal", "points": [[0, 5], [100, 5]],
                     "both_points_evidence": True}],
        "clamp_candidates": [],
    }
    ra = analyze_order(spec_a)
    hr = next(r for r in ra["target_rows"] if r["id"] == "H")
    check("A region retained", ra["statistics"]["feasible_pair_region"] is True)
    check("A sx range [1,1.1]", _approx(ra["feasible_pairs"]["sx_range_mm_per_px"][0], 1.0, 1e-5)
          and _approx(ra["feasible_pairs"]["sx_range_mm_per_px"][1], 1.1, 1e-5),
          str(ra["feasible_pairs"]["sx_range_mm_per_px"]))
    check("A H interval [100,110] width 10", _approx(hr["interval_min_mm"], 100)
          and _approx(hr["interval_max_mm"], 110) and _approx(hr["interval_width_mm"], 10),
          str(hr))
    check("A H not signable (width>0.10)", hr["signable_now"] is False)

    # B: diagonal ruler around truth (sx=1.3, sy=1.7); truth must be retained.
    from notchfolio.dual_scale import ruler_halfplanes, inside_halfplanes, box_halfplanes  # noqa: E402
    sx0, sy0 = 1.3, 1.7
    dx, dy = 100, 100
    ltrue = math.hypot(dx * sx0, dy * sy0)
    ruler_b = {"id": "R1", "dx_px": dx, "dy_px": dy,
               "length_min_mm": ltrue - 0.05, "length_max_mm": ltrue + 0.05}
    spec_b = {
        "order_id": "T-B",
        "rulers": [{"id": "R1", "points": [[10, 10], [110, 110]],
                    "length_min_mm": ltrue - 0.05, "length_max_mm": ltrue + 0.05,
                    "both_ends_photo": True}],
        "targets": [], "clamp_candidates": [],
    }
    rb = analyze_order(spec_b)
    hps_b = ruler_halfplanes(ruler_b) + box_halfplanes(1, 4, 1, 4)
    truth_inside = inside_halfplanes(sx0 ** 2, sy0 ** 2, hps_b)
    poly_uv = rb["feasible_pairs"]["polygon_uv"]
    check("B truth pair retained", truth_inside, f"Ltrue={ltrue:.3f}")
    check("B polygon non-degenerate", len(poly_uv) >= 3, str(poly_uv))

    # C: the exact trap -- each ruler and each pair plausible, no shared pair.
    spec_c = {
        "order_id": "T-C",
        "rulers": [
            {"id": "RH", "points": [[0, 0], [100, 0]], "length_min_mm": 150.0,
             "length_max_mm": 160.0, "both_ends_photo": True},          # sx in [1.5,1.6]
            {"id": "RV", "points": [[0, 0], [0, 100]], "length_min_mm": 190.0,
             "length_max_mm": 200.0, "both_ends_photo": True},           # sy in [1.9,2.0]
            {"id": "RD", "points": [[0, 0], [100, 100]], "length_min_mm": 223.6,
             "length_max_mm": 236.6, "both_ends_photo": True},          # u+v in [5.0,5.6]
        ],
        "targets": [{"id": "H", "axis": "horizontal", "points": [[0, 300], [100, 300]],
                     "both_points_evidence": True},
                    {"id": "V", "axis": "vertical", "points": [[300, 0], [300, 100]],
                     "both_points_evidence": True}],
        "clamp_candidates": [{"id": "C1", "points": [[400, 400], [500, 500]]}],
    }
    rc = analyze_order(spec_c)
    check("C status contradiction", rc["status"] == "contradiction", rc["status"])
    check("C no chosen candidate", rc["assignment"]["chosen_candidate_id"] is None)
    check("C all singles plausible", rc["contradiction"]["all_single_rulers_plausible"] is True)
    check("C all pairs plausible", rc["contradiction"]["all_pairs_plausible"] is True,
          str(rc["pair_compatibility"]))
    check("C minimal conflict is all three", set(rc["contradiction"]["minimal_conflicting_rulers"]) == {"RH", "RV", "RD"},
          str(rc["contradiction"]["minimal_conflicting_rulers"]))
    check("C targets not signable", all(r["signable_now"] is False for r in rc["target_rows"]))

    # D: tight consistent scenario with three candidates incl. forbidden old end.
    sx0, sy0 = 1.4, 1.6
    rulers_d = [
        {"id": "R1", "points": [[100, 100], [280, 220]], "both_ends_photo": True},   # dx180 dy120
        {"id": "R2", "points": [[600, 90], [860, 230]], "both_ends_photo": True},     # dx260 dy140
        {"id": "R3", "points": [[140, 520], [430, 610]], "both_ends_photo": True},    # dx290 dy90
    ]
    for r in rulers_d:
        dx = r["points"][1][0] - r["points"][0][0]
        dy = r["points"][1][1] - r["points"][0][1]
        lt = math.hypot(dx * sx0, dy * sy0)
        r["length_min_mm"] = round(lt - 0.03, 3)
        r["length_max_mm"] = round(lt + 0.03, 3)
    c_diag = {"id": "CD", "label": "black diagonal A-B", "points": [[700, 480], [820, 600]]}
    c_h = {"id": "CH", "label": "black horizontal", "points": [[120, 640], [260, 640]]}
    c_v = {"id": "CV", "label": "black vertical", "points": [[480, 470], [480, 610]]}
    c_old = {"id": "COLD", "label": "coincides with old ruler end", "points": [[50, 50], [200, 200]]}
    spec_d = {
        "order_id": "T-D", "width_gate_mm": 0.10,
        "rulers": rulers_d,
        "targets": [
            {"id": "H", "axis": "horizontal", "label": "horizontal hole spacing",
             "points": [[520, 420], [620, 420]], "both_points_evidence": True},
            {"id": "V", "axis": "vertical", "label": "vertical hole spacing",
             "points": [[360, 300], [360, 400]], "both_points_evidence": True},
        ],
        "clamp_candidates": [c_diag, c_h, c_v, c_old],
        "old_order_endpoints": [[50, 50], [900, 900]],
    }
    rd = analyze_order(spec_d)
    check("D status committed", rd["status"] == "assignment_committed", rd["status"] + " " + rd["decision"]["reason"])
    check("D forbidden old-end candidate excluded",
          next(c for c in rd["candidate_rows"] if c["id"] == "COLD")["eligible"] is False)
    chosen = rd["assignment"]["chosen_candidate_id"]
    check("D chooses an eligible candidate", chosen in {"CD", "CH", "CV"}, f"chosen={chosen}")
    ranking_ids = [item["id"] for item in rd["assignment"]["candidate_ranking"]]
    check("D chosen is the top-ranked candidate", ranking_ids[0] == chosen, str(ranking_ids))
    cd_eval = next(e for e in rd["candidate_rows"] if e["id"] == "CD")
    check("D diagonal CD itself robustly covers both", cd_eval["covers_after_return"] == "horizontal, vertical",
          str(cd_eval))
    check("D promises both axes", set(rd["assignment"]["promise"]) == {"horizontal", "vertical"},
          str(rd["assignment"]["promise"]))
    for row in rd["commitment_rows"]:
        check(f"D commitment {row['target_id']} can_commit", row["can_commit"] is True, str(row))

    # Phase 2 with the TRUE return length of the ENGINE-CHOSEN assigned pair.
    chosen_spec = next(c for c in spec_d["clamp_candidates"] if c["id"] == chosen)
    cdx = chosen_spec["points"][1][0] - chosen_spec["points"][0][0]
    cdy = chosen_spec["points"][1][1] - chosen_spec["points"][0][1]
    r_true = math.hypot(cdx * sx0, cdy * sy0)
    ret_ok = verify_return(spec_d, {"length_mm": round(r_true, 4), "candidate_id": chosen,
                                    "end_witness": {"0": True, "1": True}})
    check("D return verified_signed", ret_ok["status"] == "verified_signed",
          ret_ok.get("decision", {}).get("reason", ret_ok.get("status", "")))
    check("D return fulfils both axes", ret_ok.get("statistics", {}).get("axes_fulfilled") == 2,
          json.dumps(ret_ok.get("axis_rows", ret_ok), ensure_ascii=False))
    for a in ret_ok.get("axis_rows", []):
        check(f"D return {a['target_id']} width<=0.10", a["interval_width_mm"] <= 0.10 + 1e-9, str(a))

    # Phase 2 traps: a different candidate (even same geometry family) is rejected.
    other = next(c["id"] for c in spec_d["clamp_candidates"] if c["id"] != chosen and c["id"] != "COLD")
    ret_wrong_pos = verify_return(spec_d, {"length_mm": 100.0, "candidate_id": other,
                                           "end_witness": {"0": True, "1": True}})
    check("D wrong positions rejected", ret_wrong_pos["status"] == "wrong_positions", ret_wrong_pos["status"])
    ret_missing = verify_return(spec_d, {"length_mm": round(r_true, 4), "candidate_id": chosen,
                                          "end_witness": {"0": True, "1": False}})
    check("D missing end awaits supplement", ret_missing["status"] == "awaiting_supplement"
          and len(ret_missing["missing_evidence"]) == 1, ret_missing["status"])
    ret_badlen = verify_return(spec_d, {"length_mm": 50.0, "candidate_id": chosen,
                                       "end_witness": {"0": True, "1": True}})
    check("D incompatible return rejected", ret_badlen["status"] == "return_incompatible", ret_badlen["status"])

    # E: no evidence flags -> incomplete, no promise.
    spec_e = json.loads(json.dumps(spec_d))
    for r in spec_e["rulers"]:
        r["both_ends_photo"] = False
    re_ = analyze_order(spec_e)
    check("E unphotographed rulers excluded -> incomplete", re_["status"] == "incomplete_evidence", re_["status"])
    check("E no chosen candidate", re_["assignment"]["chosen_candidate_id"] is None)

    print()
    if failures:
        print(f"SELFTEST FAILED: {len(failures)} failure(s)")
        for f in failures:
            print(" -", f)
        return 1
    print("SELFTEST OK: all property checks passed")
    return 0


# ---------------------------------------------------------------------------
# Fixture builder: a synthetic drill-jig photo + spec + return payload
# ---------------------------------------------------------------------------

def make_fixture(out_dir: str) -> int:
    from PIL import Image, ImageDraw

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    sx0, sy0 = 1.32, 1.68
    W, H = 1000, 720
    img = Image.new("RGB", (W, H), (196, 199, 196))
    draw = ImageDraw.Draw(img)
    # Plate body with a darker border and drilled hole circles.
    draw.rectangle([30, 30, W - 30, H - 30], fill=(214, 216, 210), outline=(90, 96, 92), width=3)
    draw.text((48, 40), "BINDING DRILL JIG  /  RE-POSITIONED CAMERA  /  ORIGINAL GRID", fill=(40, 46, 44))

    def mark(p, color=(20, 20, 20), r=5):
        x, y = p
        draw.ellipse([x - r, y - r, x + r, y + r], fill=color)

    def ruler_line(p1, p2, label, margins=(0.05, 0.08)):
        dx = p2[0] - p1[0]
        dy = p2[1] - p1[1]
        lt = math.hypot(dx * sx0, dy * sy0)
        draw.line([p1, p2], fill=(30, 70, 140), width=4)
        mark(p1, (12, 12, 12), 6)
        mark(p2, (12, 12, 12), 6)
        mx = (p1[0] + p2[0]) / 2
        my = (p1[1] + p2[1]) / 2
        draw.text((mx + 8, my - 18), f"{label} {lt:.1f}mm?", fill=(20, 40, 90))
        return round(lt - margins[0], 3), round(lt + margins[1], 3), lt

    rulers_spec = []
    r_defs = [
        ("R1", (110, 110), (300, 250)),
        ("R2", (640, 100), (880, 240)),
        ("R3", (150, 500), (430, 600)),
    ]
    for rid, p1, p2 in r_defs:
        lo, hi, lt = ruler_line(p1, p2, rid)
        rulers_spec.append({"id": rid, "label": f"Diagonal work-card ruler {rid}",
                            "points": [list(p1), list(p2)],
                            "length_min_mm": lo, "length_max_mm": hi,
                            "both_ends_photo": True,
                            "note": f"work-card limits around true {lt:.3f} mm"})

    # Two target drill holes (dark bored circles with bright rims).
    h1, h2 = (500, 400), (690, 400)   # horizontal span 190
    v1, v2 = (380, 280), (380, 470)   # vertical span 190
    for p in (h1, h2, v1, v2):
        x, y = p
        draw.ellipse([x - 16, y - 16, x + 16, y + 16], fill=(120, 124, 120), outline=(70, 74, 70), width=2)
        draw.ellipse([x - 9, y - 9, x + 9, y + 9], fill=(28, 30, 28))
    draw.text((560, 418), "H hole spacing", fill=(90, 30, 30))
    draw.text((398, 360), "V hole spacing", fill=(90, 30, 30))

    # Candidate black in-situ clamp positions (six black datum marks).
    black_positions = {
        "PA": (720, 500), "PB": (850, 620),   # winning diagonal CD
        "PC": (120, 660), "PD": (260, 660),   # pure horizontal CH
        "PE": (520, 520), "PF": (520, 660),   # pure vertical CV
        "PG": (60, 60), "PH": (210, 210),     # old-order ruler endpoints (forbidden)
    }
    for name, p in black_positions.items():
        mark(p, (8, 8, 8), 7)
        draw.text((p[0] + 10, p[1] - 8), name, fill=(10, 10, 10))

    spec = {
        "order_id": "BIND-JIG-REPOSITION-20",
        "title": "Binding drill jig after camera move - dual-axis section pair",
        "scale_domain": [1.0, 2.0],
        "width_gate_mm": 0.10,
        "endpoint_match_tol_px": 2.0,
        "rulers": rulers_spec,
        "targets": [
            {"id": "H", "label": "Horizontal drill-hole spacing", "axis": "horizontal",
             "points": [list(h1), list(h2)], "both_points_evidence": True},
            {"id": "V", "label": "Vertical drill-hole spacing", "axis": "vertical",
             "points": [list(v1), list(v2)], "both_points_evidence": True},
        ],
        "clamp_candidates": [
            {"id": "CD", "label": "Black in-situ pair PA-PB (diagonal)",
             "points": [list(black_positions["PA"]), list(black_positions["PB"])],
             "black_in_situ": True, "evidence": True},
            {"id": "CH", "label": "Black in-situ pair PC-PD (horizontal)",
             "points": [list(black_positions["PC"]), list(black_positions["PD"])],
             "black_in_situ": True, "evidence": True},
            {"id": "CV", "label": "Black in-situ pair PE-PF (vertical)",
             "points": [list(black_positions["PE"]), list(black_positions["PF"])],
             "black_in_situ": True, "evidence": True},
            {"id": "COLD", "label": "Old opening ruler ends PG-PH",
             "points": [list(black_positions["PG"]), list(black_positions["PH"])],
             "black_in_situ": True, "evidence": True},
        ],
        "old_order_endpoints": [list(black_positions["PG"]), list(black_positions["PH"])],
        "note": "Synthetic verification fixture; scales ground truth sx=1.32 sy=1.68.",
    }
    img.save(out / "drill-jig-original.png")
    (out / "spec.json").write_text(_dump(spec), encoding="utf-8")

    cdx = black_positions["PB"][0] - black_positions["PA"][0]
    cdy = black_positions["PB"][1] - black_positions["PA"][1]
    r_true = math.hypot(cdx * sx0, cdy * sy0)
    ret = {"length_mm": round(r_true, 3), "candidate_id": "CD",
           "end_witness": {"0": True, "1": True},
           "witness_photos": [{"name": "clamp-return-end-A.png", "sha256": "fixture"},
                              {"name": "clamp-return-end-B.png", "sha256": "fixture"}],
           "note": "Same-grid re-photo of the clamped ruler; single reported both-end length."}
    (out / "return.json").write_text(_dump(ret), encoding="utf-8")
    (out / "ground_truth.json").write_text(_dump({
        "sx": sx0, "sy": sy0,
        "chosen_fixture_candidate": "CD",
        "cd_return_mm": round(r_true, 3),
    }), encoding="utf-8")
    # Placeholder return-photo end witnesses (the real workflow supplies photos).
    for name, label in (("return-end-A.png", "RETURN PHOTO END A / PA"),
                       ("return-end-B.png", "RETURN PHOTO END B / PB")):
        witness = Image.new("RGB", (320, 200), (225, 228, 222))
        wd = ImageDraw.Draw(witness)
        wd.rectangle([10, 10, 310, 190], outline=(60, 66, 62), width=3)
        wd.ellipse([140, 80, 180, 120], fill=(8, 8, 8))
        wd.text((24, 24), label, fill=(20, 26, 24))
        witness.save(out / name)
    print(f"Fixture written to {out}: drill-jig-original.png, spec.json, return.json "
          f"(true CD return {r_true:.3f} mm)")
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="NotchFolio dual-axis section pair tool")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p_eval = sub.add_parser("evaluate")
    p_eval.add_argument("spec")
    p_eval.add_argument("--frame", default=None)
    p_ret = sub.add_parser("verify")
    p_ret.add_argument("spec")
    p_ret.add_argument("--return", dest="return_file", required=True)
    p_fix = sub.add_parser("make-fixture")
    p_fix.add_argument("out_dir")
    args = parser.parse_args(argv)

    if args.cmd == "selftest":
        return selftest()
    if args.cmd == "make-fixture":
        return make_fixture(args.out_dir)

    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    frame = None
    if args.frame:
        import numpy as np
        from PIL import Image
        from notchfolio.frame import Frame
        rgb = np.asarray(Image.open(args.frame).convert("RGB"))
        frame = Frame(rgb, np.ones(rgb.shape[:2], dtype=bool),
                       __import__("notchfolio.frame", fromlist=["Scene"]).Scene.read(
                           {"name": "fixture", "mm_per_pixel": 1.5}))
    if args.cmd == "evaluate":
        report = analyze_order(spec, frame)
        report.pop("_spec", None)
        report.pop("_region_uv", None)
        report.pop("_evaluations", None)
        report.pop("_target_assess", None)
        print(_dump(report))
        return 0
    ret = json.loads(Path(args.return_file).read_text(encoding="utf-8"))
    report = verify_return(spec, ret, frame)
    report.pop("_spec", None)
    report.pop("_refined_region", None)
    print(_dump(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

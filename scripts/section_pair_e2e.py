#!/usr/bin/env python3
"""End-to-end verification of the dual-axis section pair protocol against the
real NotchFolio Flask app and the persistent /workspace/data store.

Also creates the honest intake record for the actual gsb_solo_200_20 order,
which cannot be evaluated until the original photo and clicked readings exist
in this environment.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, "/workspace")

from notchfolio.web import create_app  # noqa: E402
from notchfolio.store import WorkspaceStore  # noqa: E402
from notchfolio.section_order import SectionOrderRegistry  # noqa: E402

FIX = Path("/workspace/verification/fixture")
DATA = "/workspace/data"


def main() -> int:
    app = create_app(DATA)
    client = app.test_client()
    summary: dict = {}

    # 1. Verification workspace + synthetic original capture.
    r = client.post("/api/workspaces", json={"title": "【协议自检】装订钻模双轴尺合成夹具",
                                             "location": "verification/gsb_solo_200_20"})
    assert r.status_code == 201, r.get_data(as_text=True)
    ws = r.get_json()
    wid = ws["id"]
    summary["verify_workspace_id"] = wid

    png = FIX / "drill-jig-original.png"
    with png.open("rb") as fh:
        r = client.post(
            f"/api/workspaces/{wid}/captures",
            data={"photo": (fh, "drill-jig-original.png"),
                  "name": "Synthetic binding drill-jig original grid (dual-scale fixture)",
                  "mm_per_pixel": "1.5", "orientation": "upright", "light_mode": "reflected",
                  "specimen_kind": "unrecorded", "specimen_part": "unrecorded",
                  "instrument": "section-pair selftest fixture"},
            content_type="multipart/form-data",
        )
    assert r.status_code == 201, r.get_data(as_text=True)
    capture = r.get_json()
    cid = capture["id"]
    summary["verify_capture_id"] = cid
    print("workspace", wid, "capture", cid, capture["width"], "x", capture["height"])

    spec = json.loads((FIX / "spec.json").read_text(encoding="utf-8"))
    truth = json.loads((FIX / "ground_truth.json").read_text(encoding="utf-8"))

    # 2. Dry analysis through the HTTP API with pixel evidence.
    r = client.post(f"/api/workspaces/{wid}/section-order/analyze",
                    json={"spec": spec, "capture_id": cid})
    assert r.status_code == 200, r.get_data(as_text=True)
    analysis = r.get_json()["report"]
    chosen = analysis["assignment"]["chosen_candidate_id"]
    print("analyze status:", analysis["status"], "| chosen:", chosen,
          "| promise:", analysis["assignment"]["promise"])
    assert analysis["status"] == "assignment_committed"
    assert chosen == "CV", chosen
    assert set(analysis["assignment"]["promise"]) == {"horizontal", "vertical"}
    assert next(c for c in analysis["candidate_rows"] if c["id"] == "COLD")["eligible"] is False

    # 3. Save the assignment as a real Save-finding Result + order record.
    r = client.post(f"/api/workspaces/{wid}/section-order/save",
                    json={"spec": spec, "capture_id": cid})
    assert r.status_code == 201, r.get_data(as_text=True)
    saved = r.get_json()
    order = saved["order"]
    finding = saved["finding"]
    oid, fid = order["id"], finding["id"]
    summary["verify_order_id"] = oid
    summary["assignment_finding_id"] = fid
    print("saved order", oid, "finding", fid)

    r = client.get(f"/api/workspaces/{wid}/results")
    results = r.get_json()["results"]
    assert any(item["id"] == fid and item["operation"] == "section-pair" for item in results)
    r = client.get(f"/api/results/{fid}")
    detail = r.get_json()
    assert detail["report"]["status"] == "assignment_committed"
    assert "section_choice" in client.get(f"/api/results/{fid}/layers").get_json()["layers"]
    r = client.get(f"/api/results/{fid}/view.png?layer=section_choice")
    assert r.status_code == 200 and r.mimetype == "image/png" and len(r.data) > 1000
    print("finding detail + overlay view OK, png bytes:", len(r.data))

    # 4. Phase-2 return using the ENGINE-CHOSEN pair and the fixture truth scales.
    chosen_points = order["analysis"]["assignment"]["chosen"]["points"]
    cdx = chosen_points[1][0] - chosen_points[0][0]
    cdy = chosen_points[1][1] - chosen_points[0][1]
    r_return = math_hypot(cdx * truth["sx"], cdy * truth["sy"])
    ret = {"length_mm": round(r_return, 3), "candidate_id": chosen,
           "end_witness": {"0": True, "1": True},
           "note": "E2E simulated single reported both-end length with both return witnesses."}
    r = client.post(f"/api/section-orders/{oid}/return", json=ret)
    assert r.status_code == 201, r.get_data(as_text=True)
    ret_saved = r.get_json()
    ret_order = ret_saved["order"]
    ret_finding = ret_saved["finding"]
    summary["return_finding_id"] = ret_finding["id"] if ret_finding else None
    rr = ret_order["return_report"]
    print("return status:", rr["status"], "| fulfilled:", rr["statistics"]["axes_fulfilled"],
          "| reported:", ret["length_mm"])
    assert rr["status"] == "verified_signed"
    assert rr["statistics"]["axes_fulfilled"] == 2
    r = client.get(f"/api/section-orders/{oid}")
    assert r.get_json()["order"]["phase"] == "verified_signed"
    print("order reopen phase OK")

    # 5. Regression: ordinary Measured section distance and old scale cross-check.
    r = client.post(f"/api/workspaces/{wid}/measure", json={
        "operation": "distance", "captures": [cid],
        "params": {"points": [[500, 400], [690, 400]], "spacing_mm": 0.5}, "save": False})
    assert r.status_code == 200, r.get_data(as_text=True)
    dist = r.get_json()["report"]
    print("regression distance title:", dist["title"], "distance_mm:", dist["statistics"]["distance_mm"])
    assert abs(dist["statistics"]["distance_mm"] - 190 * 1.5) < 1e-6

    r1 = next(x for x in spec["rulers"] if x["id"] == "R1")
    r = client.post(f"/api/workspaces/{wid}/measure", json={
        "operation": "scale", "captures": [cid],
        "params": {"references": [{"id": "R1", "label": "R1", "points": r1["points"],
                                    "length_mm": 343.83}],
                   "min_coverage": 0.5, "relative_tolerance": 0.08}, "save": False})
    assert r.status_code == 200, r.get_data(as_text=True)
    sc = r.get_json()["report"]
    print("regression scale cross-check usable:", sc["decision"]["usable"],
          "median:", sc["statistics"]["line_median_scale"])
    assert sc["statistics"]["tested_lines"] == 1

    # 6. The REAL task intake record (no original photo / readings present here).
    store = WorkspaceStore(DATA)
    task_ws = store.create_workspace(
        "装订钻模搬机位复核 · gsb_solo_200_20（待原图与点读证据）",
        "NotchFolio Section scale pair order")
    twid = task_ws["id"]
    summary["task_workspace_id"] = twid
    intake_spec = {
        "order_id": "GSB-SOLO-200-20",
        "title": "核一张搬过机位的装订钻模照片：双轴尺交叉核验 + 单次夹尺派量",
        "scale_domain": [1.0, 2.0],
        "width_gate_mm": 0.10,
        "endpoint_match_tol_px": 2.0,
        "rulers": [],
        "targets": [],
        "clamp_candidates": [],
        "old_order_endpoints": [],
        "protocol": {
            "ruler_synthesis": "L = sqrt((dx*sx)^2 + (dy*sy)^2) with ONE shared (sx,sy) pair for all rulers",
            "adoption": "only rulers whose BOTH ends have the original photograph and work-card [min,max] lengths; no old-scale fallback",
            "pair_retention": "keep every (sx,sy) pair satisfying all adopted rulers; contradiction -> no issuance",
            "sign_gate": "sign H and V hole distances only when the full possible mm interval width <= 0.10 mm and both target points have original evidence",
            "clamp_choice": "choose exactly one pair of current black in-situ positions; exclude old-order ruler endpoints; robust over every possible return reading",
            "phase2": "after external measurement accept only the assigned two positions with both-end return-photo witness and the single reported length; missing ends -> supplement; other same-length positions do not verify",
        },
        "awaiting_inputs": [
            "the original moved-camera drill-jig photograph imported as a capture",
            "for each diagonal ruler: clicked two endpoint pixel coordinates on the same original grid and the work-card actual-length lower/upper limits (both ends photographed)",
            "the two target hole point pairs (one horizontal, one vertical) with original-evidence attestation",
            "the list of black in-situ candidate clamp positions with coordinates/labels",
            "the old order's ruler endpoint coordinates that participated in opening the order (for the independent-witness guard)",
        ],
    }
    intake_report = {
        "title": "Section scale pair order - awaiting original observations",
        "status": "awaiting_original_observations",
        "statistics": {"rulers_adopted": 0, "targets": 0, "clamp_candidates": 0,
                       "width_gate_mm": 0.10},
        "decision": {"usable": False,
                     "reason": "The workspace snapshot contains no drill-jig original photo or clicked ruler/position readings; no concrete clamp pair can be chosen without fabricating evidence. The protocol engine is installed and verified; supply the observations to produce the single choice and Save finding."},
        "required_inputs": intake_spec["awaiting_inputs"],
        "legend": "This intake record is reopenable; ordinary calibration and distance tools remain available.",
    }
    registry = SectionOrderRegistry(store.root)
    intake_order = registry.create(
        workspace_id=twid, capture_id=None, spec=intake_spec, analysis=intake_report,
        phase="awaiting_original_observations", code="GSB-SOLO-200-20")
    summary["task_intake_order_id"] = intake_order["id"]
    print("task workspace", twid, "intake order", intake_order["id"])

    (Path("/workspace/verification/e2e-summary.json")).write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\nE2E OK:", json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def math_hypot(a, b):
    import math
    return math.hypot(a, b)


if __name__ == "__main__":
    raise SystemExit(main())

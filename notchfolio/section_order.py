"""NotchFolio integration for the dual-axis section pair protocol.

Two registered operations expose the engine through the normal workbench
measurement / Save-finding pipeline:

* ``section-pair``  - cross-check diagonal rulers against shared (sx, sy)
  pairs, retain every feasible pair, gate the two hole distances at 0.10 mm
  and choose the single independent black in-situ clamp pair;
* ``section-return`` - verify the later single reported clamp length against
  the saved assignment, accepting only the assigned two positions with both
  ends witnessed by the return photograph.

``SectionOrderRegistry`` keeps the phase-1 order record and the phase-2
return state in the survey data root so a reopened workbench shows the actual
choice, the actual ruler reading and the missing evidence.  Saved results go
through :class:`notchfolio.store.WorkspaceStore` like every other finding.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import numpy as np
from PIL import Image, ImageDraw

from .colour import luminance_from_frame
from .dual_scale import analyze_order, verify_return
from .store import json_text
from .values import InputError, now_iso


SECTION_PAIR_OPERATION = "section-pair"
SECTION_RETURN_OPERATION = "section-return"

OVERLAY_LAYERS = ("section_ruler", "section_choice", "section_target", "section_candidate")


# ---------------------------------------------------------------------------
# Parameter extraction
# ---------------------------------------------------------------------------

def extract_spec(params) -> dict:
    if not isinstance(params, dict):
        raise InputError("Section pair parameters must be an object.")
    for key in ("spec", "order", "order_spec"):
        candidate = params.get(key)
        if isinstance(candidate, dict):
            return candidate
    if "rulers" in params or "clamp_candidates" in params or "targets" in params:
        return params
    raise InputError("Provide the order specification as the parameter object or under 'spec'.")


def extract_return(params) -> tuple[dict, dict]:
    spec = params.get("spec") if isinstance(params, dict) else None
    ret = params.get("return") if isinstance(params, dict) else None
    if not isinstance(spec, dict):
        raise InputError("Section return parameters must include the original order 'spec'.")
    if not isinstance(ret, dict):
        raise InputError("Section return parameters must include the 'return' reading.")
    return spec, ret


# ---------------------------------------------------------------------------
# Overlay planes (image-sized bool masks for the saved evidence layers)
# ---------------------------------------------------------------------------

def _line_mask(shape, p1, p2, width: int = 3) -> np.ndarray:
    mask = Image.new("L", (shape[1], shape[0]), 0)
    draw = ImageDraw.Draw(mask)
    draw.line([tuple(p1), tuple(p2)], fill=255, width=width)
    r = max(4, width + 2)
    for p in (p1, p2):
        draw.ellipse([p[0] - r, p[1] - r, p[0] + r, p[1] + r], fill=255)
    return np.asarray(mask) > 0


def build_overlays(frame, spec: dict, analysis: dict | None = None,
                   chosen_id: str | None = None) -> dict[str, np.ndarray]:
    h, w = frame.shape
    planes = {key: np.zeros((h, w), dtype=bool) for key in OVERLAY_LAYERS}

    def add(key, p1, p2, width=3):
        if p1 is None or p2 is None:
            return
        p1 = (max(0, min(w - 1, int(round(p1[0])))), max(0, min(h - 1, int(round(p1[1])))))
        p2 = (max(0, min(w - 1, int(round(p2[0])))), max(0, min(h - 1, int(round(p2[1])))))
        planes[key] |= _line_mask((h, w), p1, p2, width)

    for ruler in spec.get("rulers", []):
        if ruler.get("both_ends_photo") is False:
            continue
        pts = ruler.get("points")
        if pts and len(pts) == 2:
            add("section_ruler", pts[0], pts[1], 3)
    for target in spec.get("targets", []):
        pts = target.get("points")
        if pts and len(pts) == 2:
            add("section_target", pts[0], pts[1], 4)
    for cand in spec.get("clamp_candidates", []):
        pts = cand.get("points")
        if pts and len(pts) == 2:
            add("section_candidate", pts[0], pts[1], 2)

    chosen = chosen_id or (analysis or {}).get("assignment", {}).get("chosen_candidate_id")
    for cand in spec.get("clamp_candidates", []):
        if cand.get("id") == chosen and cand.get("points") and len(cand["points"]) == 2:
            add("section_choice", cand["points"][0], cand["points"][1], 6)
    return planes


def _arrays_for(frame, spec, analysis=None, chosen_id=None):
    main, valid = luminance_from_frame(frame)
    arrays = {"main": main.astype(np.float32), "support": np.asarray(frame.valid, dtype=bool)}
    arrays.update(build_overlays(frame, spec, analysis, chosen_id))
    return arrays


# ---------------------------------------------------------------------------
# Registered operation handlers
# ---------------------------------------------------------------------------

def section_pair_assessment(frame, params):
    spec = extract_spec(params)
    report = analyze_order(spec, frame)
    clean_spec = report.pop("_spec", spec)
    report.pop("_region_uv", None)
    report.pop("_evaluations", None)
    report.pop("_target_assess", None)
    arrays = _arrays_for(frame, clean_spec, report)
    return report, arrays


def section_return_assessment(frame, params):
    spec, ret = extract_return(params)
    report = verify_return(spec, ret, frame)
    report.pop("_spec", None)
    report.pop("_refined_region", None)
    chosen_id = report.get("assigned_candidate_id") or (report.get("assigned_choice") or {}).get("candidate_id")
    arrays = _arrays_for(frame, spec, chosen_id=chosen_id)
    return report, arrays


# ---------------------------------------------------------------------------
# Persistent order registry (separate small SQLite database in the data root)
# ---------------------------------------------------------------------------

ORDER_SCHEMA = """
CREATE TABLE IF NOT EXISTS section_order(
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL,
  capture_id TEXT,
  code TEXT,
  phase TEXT NOT NULL,
  spec TEXT NOT NULL,
  analysis TEXT NOT NULL,
  result_id TEXT,
  return_input TEXT,
  return_report TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS section_orders_by_workspace ON section_order(workspace_id);
"""


class SectionOrderRegistry:
    def __init__(self, data_root: str | Path):
        self.root = Path(data_root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = self.root / "section_orders.sqlite3"
        with closing(self.connect()) as conn:
            conn.executescript(ORDER_SCHEMA)

    def connect(self):
        connection = sqlite3.connect(self.db, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def evidence_dir(self, order_id: str) -> Path:
        directory = self.root / "section_returns" / order_id
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def create(self, *, workspace_id: str, capture_id: str | None, spec: dict,
               analysis: dict, phase: str = "assigned", result_id: str | None = None,
               code: str = "") -> dict:
        order_id = uuid4().hex
        stamp = now_iso()
        with closing(self.connect()) as conn:
            conn.execute(
                "INSERT INTO section_order (id,workspace_id,capture_id,code,phase,spec,analysis,"
                "result_id,return_input,return_report,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (order_id, workspace_id, capture_id, code or spec.get("order_id", ""), phase,
                 json_text(spec), json_text(analysis), result_id, None, None, stamp, stamp),
            )
            conn.commit()
        return self.get(order_id)

    def get(self, order_id: str) -> dict:
        with closing(self.connect()) as conn:
            row = conn.execute("SELECT * FROM section_order WHERE id=?", (order_id,)).fetchone()
        if row is None:
            from .store import MissingRecord
            raise MissingRecord("The section pair order no longer exists.")
        return self._row(row)

    def list_for_workspace(self, workspace_id: str) -> list[dict]:
        with closing(self.connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM section_order WHERE workspace_id=? ORDER BY created_at DESC,id",
                (workspace_id,),
            ).fetchall()
        return [self._row(row, full=False) for row in rows]

    def attach_result(self, order_id: str, result_id: str) -> dict:
        stamp = now_iso()
        with closing(self.connect()) as conn:
            conn.execute("UPDATE section_order SET result_id=?, updated_at=? WHERE id=?",
                         (result_id, stamp, order_id))
            conn.commit()
        return self.get(order_id)

    def record_return(self, order_id: str, return_input: dict, return_report: dict,
                      result_id: str | None = None) -> dict:
        phase = {
            "verified_signed": "verified_signed",
            "verified_range_only": "verified_range_only",
            "awaiting_supplement": "awaiting_supplement",
            "wrong_positions": "wrong_positions",
            "return_incompatible": "return_incompatible",
            "original_contradiction": "contradiction",
            "no_assignment": "no_assignment",
        }.get(return_report.get("status"), "return_received")
        stamp = now_iso()
        with closing(self.connect()) as conn:
            conn.execute(
                "UPDATE section_order SET phase=?, return_input=?, return_report=?, "
                "result_id=COALESCE(?, result_id), updated_at=? WHERE id=?",
                (phase, json_text(return_input), json_text(return_report), result_id, stamp, order_id),
            )
            conn.commit()
        return self.get(order_id)

    @staticmethod
    def _row(row, full: bool = True) -> dict:
        record = {
            "id": row["id"], "workspace_id": row["workspace_id"], "capture_id": row["capture_id"],
            "code": row["code"], "phase": row["phase"], "result_id": row["result_id"],
            "created_at": row["created_at"], "updated_at": row["updated_at"],
            "title": json.loads(row["spec"] or "{}").get("title", ""),
        }
        if full:
            record["spec"] = json.loads(row["spec"])
            record["analysis"] = json.loads(row["analysis"])
            record["return_input"] = json.loads(row["return_input"]) if row["return_input"] else None
            record["return_report"] = json.loads(row["return_report"]) if row["return_report"] else None
        return record

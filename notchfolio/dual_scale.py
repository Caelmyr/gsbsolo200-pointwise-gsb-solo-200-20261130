"""Dual-axis section scale cross-check for a re-positioned drill-jig photo.

The photo has no skew, but the horizontal and vertical millimetres-per-pixel
scales may differ.  Both this-time scales are constrained to ``[1, 2]``
mm/px by the field brief.  A diagonal ruler whose pixel endpoints differ by
``(dx, dy)`` has physical length

    L(sx, sy) = sqrt((dx * sx)^2 + (dy * sy)^2)

where ``sx`` is the horizontal scale and ``sy`` the vertical scale.  Every
adopted ruler contributes an inclusive work-card interval ``[Llo, Lhi]``.
The engine keeps the *whole shared pair region* of ``(sx, sy)`` that satisfies
every adopted ruler at once -- never two independent per-axis ranges.

The same shared pair region drives:

* the possible mm interval of the horizontal / vertical hole distances and
  the 0.10 mm signing width gate;
* the single independent clamp assignment, chosen so that **every** reading
  the return ruler could report under the original feasible pairs still lets
  a promised hole distance collapse inside the gate;
* the post-return verification of the assigned pair only (both ends must have
  return-photo witness; other positions, even at the same length, are rejected).

The geometry is exact in the squared-scale plane ``(u, v) = (sx**2, sy**2)``:
each ruler interval becomes two linear half-planes
``Llo**2 <= dx**2*u + dy**2*v <= Lhi**2`` and the scale box becomes
``[s0**2, s1**2]**2``.  Their intersection is a convex polygon (or a segment /
point / empty set).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

import numpy as np

from .values import InputError, value_range

GATE_MM_DEFAULT = 0.10
SCALE_MIN_DEFAULT = 1.0
SCALE_MAX_DEFAULT = 2.0
MAX_RULERS = 12
MAX_CANDIDATES = 24
MAX_TARGETS = 8
PAIR_SAMPLE_LIMIT = 420
SWEEP_STEPS = 721
MATCH_TOL_PX_DEFAULT = 2.0
EPS = 1e-9


# ---------------------------------------------------------------------------
# Spec parsing
# ---------------------------------------------------------------------------

def _point(value: Any, label: str) -> tuple[float, float]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)) or len(value) != 2:
        raise InputError(f"{label} must be a [x, y] pixel pair.")
    x = value_range(value[0], f"{label} x", -100000, 100000)
    y = value_range(value[1], f"{label} y", -100000, 100000)
    return float(x), float(y)


def _points(value: Any, label: str, count: int = 2) -> list[tuple[float, float]]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)) or len(value) != count:
        raise InputError(f"{label} must contain exactly {count} points.")
    return [_point(item, f"{label} point {i + 1}") for i, item in enumerate(value)]


def _flag(source: Mapping[str, Any], *keys: str, default: bool = False) -> bool:
    for key in keys:
        if key in source and source[key] is not None:
            return bool(source[key])
    return default


def normalize_spec(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Validate the order specification and return a plain JSON-safe dict."""
    if not isinstance(raw, Mapping):
        raise InputError("Section pair order must be a JSON object.")

    domain = raw.get("scale_domain", [SCALE_MIN_DEFAULT, SCALE_MAX_DEFAULT])
    if not isinstance(domain, Sequence) or isinstance(domain, (str, bytes)) or len(domain) != 2:
        raise InputError("scale_domain must be [min_mm_per_px, max_mm_per_px].")
    s0 = value_range(domain[0], "Horizontal/vertical scale lower bound", 0.001, 10)
    s1 = value_range(domain[1], "Horizontal/vertical scale upper bound", 0.001, 10)
    if s1 <= s0:
        raise InputError("scale_domain upper bound must exceed its lower bound.")

    gate = value_range(raw.get("width_gate_mm", GATE_MM_DEFAULT), "Signing interval width gate (mm)", 0.001, 10)
    match_tol = value_range(
        raw.get("endpoint_match_tol_px", MATCH_TOL_PX_DEFAULT), "Old endpoint match tolerance (px)", 0, 50
    )

    rulers_raw = raw.get("rulers", [])
    if not isinstance(rulers_raw, Sequence) or isinstance(rulers_raw, (str, bytes)):
        raise InputError("rulers must be a list.")
    if not 0 <= len(rulers_raw) <= MAX_RULERS:
        raise InputError(f"rulers must contain 0 to {MAX_RULERS} lines.")

    rulers: list[dict[str, Any]] = []
    for i, row in enumerate(rulers_raw):
        if not isinstance(row, Mapping):
            raise InputError(f"Ruler {i + 1} must be an object.")
        pts = _points(row.get("points"), f"Ruler {row.get('id', i + 1)} endpoints")
        lo = value_range(row.get("length_min_mm", row.get("lo_mm")), f"Ruler {i + 1} work-card lower length (mm)", 0.001, 6000)
        hi = value_range(row.get("length_max_mm", row.get("hi_mm", row.get("length_mm"))),
                          f"Ruler {i + 1} work-card upper length (mm)", 0.001, 6000)
        if hi < lo:
            raise InputError(f"Ruler {i + 1} upper length must be at least its lower length.")
        dx = pts[1][0] - pts[0][0]
        dy = pts[1][1] - pts[0][1]
        if math.hypot(dx, dy) < 3:
            raise InputError(f"Ruler {i + 1} endpoints must be at least three pixels apart.")
        rulers.append({
            "id": str(row.get("id", f"R{i + 1}"))[:40],
            "label": str(row.get("label", row.get("name", f"Ruler {i + 1}")))[:90],
            "points": [[pts[0][0], pts[0][1]], [pts[1][0], pts[1][1]]],
            "dx_px": dx, "dy_px": dy,
            "length_min_mm": lo, "length_max_mm": hi,
            # Adoption gate: both ends must have a real photograph.  A missing
            # end or an unclear shot never falls back to the old recorded scale.
            "both_ends_photo": _flag(row, "both_ends_photo", "both_ends_evidenced", "has_both_photos", default=False),
            "coverage": row.get("coverage"),
            "adopt": _flag(row, "adopt", default=True),
            "note": str(row.get("note", ""))[:300],
        })

    targets_raw = raw.get("targets", [])
    if not isinstance(targets_raw, Sequence) or isinstance(targets_raw, (str, bytes)):
        raise InputError("targets must be a list.")
    if len(targets_raw) > MAX_TARGETS:
        raise InputError(f"targets may contain at most {MAX_TARGETS} holes.")
    targets: list[dict[str, Any]] = []
    for i, row in enumerate(targets_raw):
        if not isinstance(row, Mapping):
            raise InputError(f"Target {i + 1} must be an object.")
        axis = str(row.get("axis", row.get("orientation", "horizontal"))).lower()
        if axis not in ("horizontal", "vertical", "h", "v", "x", "y"):
            raise InputError(f"Target {i + 1} axis must be horizontal or vertical.")
        axis = "horizontal" if axis in ("horizontal", "h", "x") else "vertical"
        pts = _points(row.get("points"), f"Target {row.get('id', i + 1)} endpoints")
        dx = pts[1][0] - pts[0][0]
        dy = pts[1][1] - pts[0][1]
        span = abs(dx) if axis == "horizontal" else abs(dy)
        if span < 1:
            raise InputError(f"Target {i + 1} has no {axis} pixel span.")
        targets.append({
            "id": str(row.get("id", f"T{i + 1}"))[:40],
            "label": str(row.get("label", f"{axis} hole distance"))[:90],
            "axis": axis,
            "points": [[pts[0][0], pts[0][1]], [pts[1][0], pts[1][1]]],
            "dx_px": dx, "dy_px": dy,
            "span_px": span,
            "cross_px": abs(dy) if axis == "horizontal" else abs(dx),
            "both_points_evidence": _flag(row, "both_points_evidence", "both_points_photo", "evidence", default=False),
            "note": str(row.get("note", ""))[:300],
        })

    candidates_raw = raw.get("clamp_candidates", raw.get("candidates", []))
    if not isinstance(candidates_raw, Sequence) or isinstance(candidates_raw, (str, bytes)):
        raise InputError("clamp_candidates must be a list.")
    if len(candidates_raw) > MAX_CANDIDATES:
        raise InputError(f"clamp_candidates may contain at most {MAX_CANDIDATES} pairs.")
    candidates: list[dict[str, Any]] = []
    for i, row in enumerate(candidates_raw):
        if not isinstance(row, Mapping):
            raise InputError(f"Clamp candidate {i + 1} must be an object.")
        pts = _points(row.get("points"), f"Clamp candidate {row.get('id', i + 1)} positions")
        dx = pts[1][0] - pts[0][0]
        dy = pts[1][1] - pts[0][1]
        if math.hypot(dx, dy) < 3:
            raise InputError(f"Clamp candidate {i + 1} positions must be at least three pixels apart.")
        candidates.append({
            "id": str(row.get("id", f"C{i + 1}"))[:40],
            "label": str(row.get("label", f"Black in-situ pair {i + 1}"))[:90],
            "points": [[pts[0][0], pts[0][1]], [pts[1][0], pts[1][1]]],
            "dx_px": dx, "dy_px": dy,
            "black_in_situ": _flag(row, "black_in_situ", "is_black_position", "black", default=True),
            "evidence": _flag(row, "evidence", "both_positions_evidenced", "in_original", default=True),
            "forbidden": _flag(row, "forbidden", "uses_old_endpoints", "old_ruler_endpoint", default=False),
            "note": str(row.get("note", ""))[:300],
        })

    old_endpoints: list[tuple[float, float]] = []
    for i, item in enumerate(raw.get("old_order_endpoints", []) or []):
        old_endpoints.append(_point(item, f"Old order ruler endpoint {i + 1}"))

    return {
        "order_id": str(raw.get("order_id", raw.get("id", "")))[:64],
        "title": str(raw.get("title", "Section pair order"))[:120],
        "scale_domain": [s0, s1],
        "width_gate_mm": gate,
        "endpoint_match_tol_px": match_tol,
        "rulers": rulers,
        "targets": targets,
        "clamp_candidates": candidates,
        "old_order_endpoints": [[x, y] for x, y in old_endpoints],
        "return_length_tolerance_mm": value_range(
            raw.get("return_length_tolerance_mm", 0.0), "Return reading tolerance (mm)", 0, 50
        ),
        "note": str(raw.get("note", ""))[:600],
    }


# ---------------------------------------------------------------------------
# Convex polygon / half-plane geometry in (u, v) = (sx^2, sy^2)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class HalfPlane:
    a: float  # a*u + b*v <= c
    b: float
    c: float
    tag: str = ""

    def signed(self, u: float, v: float) -> float:
        return self.a * u + self.b * v - self.c


def box_halfplanes(u0: float, u1: float, v0: float, v1: float) -> list[HalfPlane]:
    return [
        HalfPlane(1, 0, u1, "sx_max"),
        HalfPlane(-1, 0, -u0, "sx_min"),
        HalfPlane(0, 1, v1, "sy_max"),
        HalfPlane(0, -1, -v0, "sy_min"),
    ]


def ruler_halfplanes(ruler: Mapping[str, Any]) -> list[HalfPlane]:
    a = ruler["dx_px"] ** 2
    b = ruler["dy_px"] ** 2
    lo2 = ruler["length_min_mm"] ** 2
    hi2 = ruler["length_max_mm"] ** 2
    return [
        HalfPlane(a, b, hi2, f"{ruler['id']}_hi"),
        HalfPlane(-a, -b, -lo2, f"{ruler['id']}_lo"),
    ]


def clip_polygon(poly: list[tuple[float, float]], hp: HalfPlane, tol: float = 1e-8) -> list[tuple[float, float]]:
    """Sutherland-Hodgman clipping of a convex polygon by ``a*u+b*v <= c``."""
    if not poly:
        return []
    out: list[tuple[float, float]] = []
    n = len(poly)
    for i in range(n):
        sx, sy = poly[i - 1]
        ex, ey = poly[i]
        ds = hp.signed(sx, sy)
        de = hp.signed(ex, ey)
        s_in = ds <= tol
        e_in = de <= tol
        if e_in:
            if not s_in:
                denom = ds - de
                t = ds / denom if abs(denom) > 1e-15 else 0.0
                t = min(1.0, max(0.0, t))
                out.append((sx + t * (ex - sx), sy + t * (ey - sy)))
            out.append((ex, ey))
        elif s_in:
            denom = ds - de
            t = ds / denom if abs(denom) > 1e-15 else 0.0
            t = min(1.0, max(0.0, t))
            out.append((sx + t * (ex - sx), sy + t * (ey - sy)))
    return dedupe_points(out)


def dedupe_points(points: Sequence[tuple[float, float]], digits: int = 9) -> list[tuple[float, float]]:
    cleaned: list[tuple[float, float]] = []
    for p in points:
        q = (round(float(p[0]), digits), round(float(p[1]), digits))
        if not cleaned or math.hypot(q[0] - cleaned[-1][0], q[1] - cleaned[-1][1]) > 10 ** (-digits) * 4:
            cleaned.append(q)
    if len(cleaned) > 1 and math.hypot(cleaned[0][0] - cleaned[-1][0], cleaned[0][1] - cleaned[-1][1]) < 1e-7:
        cleaned.pop()
    return cleaned


def polygon_area(poly: Sequence[tuple[float, float]]) -> float:
    if len(poly) < 3:
        return 0.0
    total = 0.0
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1], strict=True):
        total += x1 * y2 - x2 * y1
    return abs(total) / 2.0


def intersect_region(hps: Sequence[HalfPlane], u0: float, u1: float, v0: float, v1: float) -> list[tuple[float, float]]:
    poly = [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
    for hp in hps:
        poly = clip_polygon(poly, hp)
        if not poly:
            return []
    return poly


def region_extrema(poly: Sequence[tuple[float, float]]) -> dict[str, float]:
    us = [p[0] for p in poly]
    vs = [p[1] for p in poly]
    return {"u_min": min(us), "u_max": max(us), "v_min": min(vs), "v_max": max(vs)}


def inside_halfplanes(u: float, v: float, hps: Sequence[HalfPlane], tol: float = 1e-7) -> bool:
    return all(hp.signed(u, v) <= tol for hp in hps)


def sample_region(poly: Sequence[tuple[float, float]], hps: Sequence[HalfPlane],
                  s0: float, s1: float, limit: int = PAIR_SAMPLE_LIMIT) -> list[dict[str, float]]:
    """Dense lattice samples of the retained pair region, mapped to (sx, sy)."""
    u0, u1 = s0 * s0, s1 * s1
    v0, v1 = s0 * s0, s1 * s1
    grid = 170
    samples: list[tuple[float, float]] = []
    for iu in range(grid + 1):
        u = u0 + (u1 - u0) * iu / grid
        for iv in range(grid + 1):
            v = v0 + (v1 - v0) * iv / grid
            if inside_halfplanes(u, v, hps):
                samples.append((u, v))
    for u, v in poly:
        samples.append((u, v))
    # Deterministic thinning that keeps the polygon boundary represented.
    if len(samples) > limit:
        stride = math.ceil(len(samples) / limit)
        samples = samples[::stride][:limit]
    out = []
    for u, v in samples:
        out.append({"sx": round(math.sqrt(max(u, 0.0)), 6), "sy": round(math.sqrt(max(v, 0.0)), 6),
                     "u": round(u, 6), "v": round(v, 6)})
    return out


# ---------------------------------------------------------------------------
# Region evaluation for targets and clamp chords
# ---------------------------------------------------------------------------

def scale_interval_for_axis(poly: Sequence[tuple[float, float]], axis: str) -> tuple[float, float]:
    """Possible scale (mm/px) interval of one axis over the pair polygon."""
    ext = region_extrema(poly)
    if axis == "horizontal":
        return math.sqrt(ext["u_min"]), math.sqrt(ext["u_max"])
    return math.sqrt(ext["v_min"]), math.sqrt(ext["v_max"])


def distance_interval(poly: Sequence[tuple[float, float]], span_px: float, axis: str) -> tuple[float, float, float]:
    s_lo, s_hi = scale_interval_for_axis(poly, axis)
    lo = span_px * s_lo
    hi = span_px * s_hi
    return lo, hi, hi - lo


def chord_endpoints(poly: Sequence[tuple[float, float]], alpha: float, beta: float, rho: float
                    ) -> list[tuple[float, float]]:
    """Intersection points of convex polygon with the line alpha*u + beta*v = rho."""
    hits: list[tuple[float, float]] = []
    n = len(poly)
    for i in range(n):
        p = poly[i - 1]
        q = poly[i]
        fp = alpha * p[0] + beta * p[1] - rho
        fq = alpha * q[0] + beta * q[1] - rho
        if abs(fp) <= 1e-7 and not any(math.hypot(p[0] - h[0], p[1] - h[1]) < 1e-7 for h in hits):
            hits.append(p)
        if abs(fq) <= 1e-7 and not any(math.hypot(q[0] - h[0], q[1] - h[1]) < 1e-7 for h in hits):
            hits.append(q)
        if fp * fq < 0:
            t = fp / (fp - fq)
            hit = (p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1]))
            if not any(math.hypot(hit[0] - h[0], hit[1] - h[1]) < 1e-6 for h in hits):
                hits.append(hit)
    if len(hits) < 2:
        return hits
    # The chord endpoints are the two most separated hits.
    best = (hits[0], hits[1], -1.0)
    for i, a in enumerate(hits):
        for b in hits[i + 1:]:
            d = (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2
            if d > best[2]:
                best = (a, b, d)
    return [best[0], best[1]]


def chord_scale_spreads(poly: Sequence[tuple[float, float]], alpha: float, beta: float, rho: float
                        ) -> tuple[float, float] | None:
    """Scale spreads (mm/px) along the chord alpha*u+beta*v=rho."""
    ends = chord_endpoints(poly, alpha, beta, rho)
    if len(ends) < 2:
        return None
    us = [p[0] for p in ends]
    vs = [p[1] for p in ends]
    return math.sqrt(max(us)) - math.sqrt(min(us)), math.sqrt(max(vs)) - math.sqrt(min(vs))


def chord_widths(poly: Sequence[tuple[float, float]], alpha: float, beta: float, rho: float,
                 h_span: float, v_span: float) -> tuple[float, float, tuple[float, float] | None]:
    spreads = chord_scale_spreads(poly, alpha, beta, rho)
    if spreads is None:
        return 0.0, 0.0, None
    sx_spread, sy_spread = spreads
    w_h = h_span * sx_spread if h_span else 0.0
    w_v = v_span * sy_spread if v_span else 0.0
    ends = chord_endpoints(poly, alpha, beta, rho)
    us = [p[0] for p in ends]
    vs = [p[1] for p in ends]
    return w_h, w_v, (min(us), max(us), min(vs), max(vs))


def _golden_max(function, lo: float, hi: float, iterations: int = 48) -> float:
    """Maximise a scalar function on [lo, hi] with golden-section search."""
    gr = (math.sqrt(5.0) - 1.0) / 2.0
    c = hi - gr * (hi - lo)
    d = lo + gr * (hi - lo)
    fc, fd = function(c), function(d)
    for _ in range(iterations):
        if fc > fd:
            hi, d, fd = d, c, fc
            c = hi - gr * (hi - lo)
            fc = function(c)
        else:
            lo, c, fc = c, d, fd
            d = lo + gr * (hi - lo)
            fd = function(d)
    return max(function((lo + hi) / 2), fc, fd)


def worst_chord_scale_spreads(poly: Sequence[tuple[float, float]], cand: Mapping[str, Any],
                              steps: int = SWEEP_STEPS) -> tuple[float, float, float, float]:
    """Worst post-return scale spreads over every compatible clamp reading.

    The return fixes ``alpha*u + beta*v = R**2``.  We sweep rho across the
    clamp's projection of the pair polygon and refine the global maxima with
    golden-section search around the best sweep brackets.  The returned
    spreads are in mm/px; a target of pixel span S has worst post-return mm
    width ``S * spread``.
    """
    alpha = cand["dx_px"] ** 2
    beta = cand["dy_px"] ** 2
    qs = [alpha * u + beta * v for u, v in poly]
    q_lo, q_hi = min(qs), max(qs)
    if q_hi - q_lo < 1e-12:
        spreads = chord_scale_spreads(poly, alpha, beta, q_lo) or (0.0, 0.0)
        return spreads[0], spreads[1], math.sqrt(max(q_lo, 0)), math.sqrt(max(q_hi, 0))

    def spreads_at(rho: float) -> tuple[float, float]:
        return chord_scale_spreads(poly, alpha, beta, rho) or (0.0, 0.0)

    rhos = [q_lo + (q_hi - q_lo) * i / steps for i in range(steps + 1)]
    # Include every polygon-vertex projection (slab boundaries).
    rhos = sorted(set([round(r, 12) for r in rhos] + [round(q, 12) for q in qs]))
    sx_values = [spreads_at(r)[0] for r in rhos]
    sy_values = [spreads_at(r)[1] for r in rhos]

    def refined_max(values: list[float], axis_index: int) -> float:
        best_i = max(range(len(values)), key=lambda i: values[i])
        lo = rhos[max(0, best_i - 1)]
        hi = rhos[min(len(rhos) - 1, best_i + 1)]
        if hi <= lo:
            return values[best_i]
        return _golden_max(lambda r: spreads_at(r)[axis_index], lo, hi)

    worst_sx = max(max(sx_values), refined_max(sx_values, 0))
    worst_sy = max(max(sy_values), refined_max(sy_values, 1))
    return worst_sx, worst_sy, math.sqrt(max(q_lo, 0.0)), math.sqrt(max(q_hi, 0.0))


def worst_post_return_widths(poly: Sequence[tuple[float, float]], cand: Mapping[str, Any],
                             h_span: float, v_span: float, steps: int = SWEEP_STEPS
                             ) -> tuple[float, float, float, float]:
    """Backwards-compatible span-multiplied wrapper (first H/V spans)."""
    worst_sx, worst_sy, r_min, r_max = worst_chord_scale_spreads(poly, cand, steps)
    return h_span * worst_sx if h_span else 0.0, v_span * worst_sy if v_span else 0.0, r_min, r_max


# ---------------------------------------------------------------------------
# Pixel evidence against the stored original frame (optional)
# ---------------------------------------------------------------------------

def pixel_point_evidence(frame: Any, x: float, y: float, radius: int = 2) -> dict[str, Any]:
    if frame is None:
        return {"checked": False}
    h, w = frame.shape
    xi, yi = int(round(x)), int(round(y))
    x0, x1 = max(0, xi - radius), min(w, xi + radius + 1)
    y0, y1 = max(0, yi - radius), min(h, yi + radius + 1)
    if x0 >= x1 or y0 >= y1:
        return {"checked": True, "inside": False, "support_fraction": 0.0}
    valid = np.asarray(frame.valid)[y0:y1, x0:x1]
    rgb = np.asarray(frame.rgb)[y0:y1, x0:x1]
    grey = rgb.mean(axis=2)
    return {
        "checked": True,
        "inside": True,
        "support_fraction": round(float(valid.mean()), 4),
        "centre_valid": bool(frame.valid[yi, xi]) if 0 <= yi < h and 0 <= xi < w else False,
        "mean_luminance": round(float(grey[valid].mean()), 2) if valid.any() else None,
        "dark_fraction": round(float((grey < 90).mean()), 4),
    }


# ---------------------------------------------------------------------------
# Main analysis
# ---------------------------------------------------------------------------

def _match_old_endpoint(point: Sequence[float], old_points: Sequence[Sequence[float]], tol: float) -> str | None:
    for i, (ox, oy) in enumerate(old_points):
        if math.hypot(point[0] - ox, point[1] - oy) <= tol:
            return f"old_endpoint_{i + 1}@{ox:g},{oy:g}"
    return None


def analyze_order(raw_spec: Mapping[str, Any], frame: Any = None) -> dict[str, Any]:
    spec = normalize_spec(raw_spec)
    s0, s1 = spec["scale_domain"]
    u0, u1 = s0 * s0, s1 * s1
    v0, v1 = s0 * s0, s1 * s1
    gate = spec["width_gate_mm"]

    adopted = [r for r in spec["rulers"] if r["adopt"] and r["both_ends_photo"]]
    excluded = [
        {"id": r["id"], "label": r["label"], "reason": (
            "not marked adopted" if not r["adopt"] else
            "both-end real photograph evidence missing; old scale may not be substituted")}
        for r in spec["rulers"] if r not in adopted
    ]

    ruler_rows: list[dict[str, Any]] = []
    all_hps: list[HalfPlane] = box_halfplanes(u0, u1, v0, v1)
    per_ruler_poly: dict[str, list[tuple[float, float]]] = {}
    for r in spec["rulers"]:
        hps = ruler_halfplanes(r)
        poly_single = intersect_region(box_halfplanes(u0, u1, v0, v1) + hps, u0, u1, v0, v1)
        per_ruler_poly[r["id"]] = poly_single
        px_ev = [pixel_point_evidence(frame, p[0], p[1]) for p in r["points"]] if frame is not None else None
        row = {
            "id": r["id"], "label": r["label"],
            "dx_px": round(r["dx_px"], 3), "dy_px": round(r["dy_px"], 3),
            "pixels": round(math.hypot(r["dx_px"], r["dy_px"]), 2),
            "length_min_mm": r["length_min_mm"], "length_max_mm": r["length_max_mm"],
            "both_ends_photo": r["both_ends_photo"], "adopted": r in adopted,
            "single_ruler_feasible": bool(poly_single),
        }
        if px_ev is not None:
            row["endpoint_support"] = [e.get("support_fraction") for e in px_ev]
            row["endpoint_luminance"] = [e.get("mean_luminance") for e in px_ev]
        ruler_rows.append(row)

    # Pairwise compatibility among adopted rulers (the "each pair works" check).
    pair_compat: list[dict[str, Any]] = []
    for i, ra in enumerate(adopted):
        for rb in adopted[i + 1:]:
            hps = ruler_halfplanes(ra) + ruler_halfplanes(rb)
            poly_pair = intersect_region(box_halfplanes(u0, u1, v0, v1) + hps, u0, u1, v0, v1)
            pair_compat.append({"rulers": [ra["id"], rb["id"]], "common_pair": bool(poly_pair)})

    region: list[tuple[float, float]] = []
    if adopted:
        hps = box_halfplanes(u0, u1, v0, v1)
        for r in adopted:
            hps.extend(ruler_halfplanes(r))
        region = intersect_region(hps, u0, u1, v0, v1)

    contradiction = None
    if not region:
        minimal_conflict = _minimal_conflict(adopted, u0, u1, v0, v1)
        contradiction = {
            "status": "no_shared_pair",
            "adopted_rulers": [r["id"] for r in adopted],
            "all_single_rulers_plausible": all(per_ruler_poly[r["id"]] for r in adopted),
            "all_pairs_plausible": all(item["common_pair"] for item in pair_compat) if pair_compat else True,
            "minimal_conflicting_rulers": minimal_conflict,
            "message": ("Each ruler or ruler pair can be read on some conversion, but no single "
                        "horizontal/vertical scale pair satisfies every adopted ruler."),
            "action": "Keep the contradiction and do not issue a distance signature or clamp commitment.",
        }

    ext = region_extrema(region) if region else None
    pair_samples = sample_region(region, _all_constraint_hps(adopted, u0, u1, v0, v1), s0, s1) if region else []
    feasible_pairs = {
        "retained": bool(region),
        "pair_count_sampled": len(pair_samples),
        "sx_range_mm_per_px": [round(math.sqrt(ext["u_min"]), 6), round(math.sqrt(ext["u_max"]), 6)] if ext else None,
        "sy_range_mm_per_px": [round(math.sqrt(ext["v_min"]), 6), round(math.sqrt(ext["v_max"]), 6)] if ext else None,
        "polygon_uv": [[round(u, 6), round(v, 6)] for u, v in region],
        "samples": pair_samples,
        "note": "Pairs are retained jointly as the mapped polygon; the two ranges are marginal extrema, not independent choices.",
    }

    # Target distance intervals over the shared pair region.
    target_rows: list[dict[str, Any]] = []
    target_assess: dict[str, dict[str, Any]] = {}
    for t in spec["targets"]:
        ev0 = pixel_point_evidence(frame, t["points"][0][0], t["points"][0][1]) if frame is not None else None
        ev1 = pixel_point_evidence(frame, t["points"][1][0], t["points"][1][1]) if frame is not None else None
        pixel_ok = True
        if ev0 is not None and ev1 is not None:
            pixel_ok = bool(ev0.get("centre_valid", True) and ev1.get("centre_valid", True)
                            and (ev0.get("support_fraction") or 0) > 0.5
                            and (ev1.get("support_fraction") or 0) > 0.5)
        evidence_ok = bool(t["both_points_evidence"] and pixel_ok)
        if region:
            lo, hi, width = distance_interval(region, t["span_px"], t["axis"])
        else:
            lo = hi = width = None
        signable = bool(region and evidence_ok and width is not None and width <= gate + 1e-9)
        deficiencies = []
        if not t["both_points_evidence"]:
            deficiencies.append("Both target points lack attested original-photo evidence")
        elif frame is not None and not pixel_ok:
            deficiencies.append("One or both target pixels lack stored image support")
        if region and width is not None and width > gate + 1e-9:
            deficiencies.append(f"Possible interval width {width:.4f} mm exceeds the {gate:.2f} mm gate")
        if not region:
            deficiencies.append("No shared scale pair; interval cannot be bounded")
        row = {
            "id": t["id"], "label": t["label"], "axis": t["axis"],
            "span_px": round(t["span_px"], 2), "cross_axis_px": round(t["cross_px"], 2),
            "interval_min_mm": rounded(lo, 4) if lo is not None else None,
            "interval_max_mm": rounded(hi, 4) if hi is not None else None,
            "interval_width_mm": rounded(width, 4) if width is not None else None,
            "gate_mm": gate, "both_points_evidence": t["both_points_evidence"],
            "pixel_evidence_ok": pixel_ok if frame is not None else None,
            "signable_now": signable,
            "deficiency": "; ".join(deficiencies) or None,
        }
        target_rows.append(row)
        target_assess[t["id"]] = {"spec": t, "row": row, "evidence_ok": evidence_ok,
                                   "interval": (lo, hi, width) if region else None}

    # Candidate clamp evaluation.  Robustness is computed per target span:
    # the sweep yields worst post-return scale spreads (mm/px), and each hole
    # distance width is its pixel span times the matching axis spread.
    candidate_rows: list[dict[str, Any]] = []
    evaluations: list[dict[str, Any]] = []
    axis_targets = {"horizontal": [t for t in spec["targets"] if t["axis"] == "horizontal"],
                    "vertical": [t for t in spec["targets"] if t["axis"] == "vertical"]}

    for c in spec["clamp_candidates"]:
        exclusion = None
        if c["forbidden"]:
            exclusion = "Marked as an old-order ruler endpoint / participating opening scale"
        else:
            for p in c["points"]:
                hit = _match_old_endpoint(p, spec["old_order_endpoints"], spec["endpoint_match_tol_px"])
                if hit:
                    exclusion = f"Position {p[0]:g},{p[1]:g} matches {hit}; old ruler ends cannot be independent witnesses"
                    break
        if not c["black_in_situ"] or not c["evidence"]:
            exclusion = exclusion or "Candidate positions are not attested black in-situ positions on the original photo"
        darkness = [pixel_point_evidence(frame, p[0], p[1], radius=3).get("mean_luminance")
                    if frame is not None else None for p in c["points"]]

        ev: dict[str, Any] = {"id": c["id"], "label": c["label"], "points": c["points"],
                              "dx_px": c["dx_px"], "dy_px": c["dy_px"],
                              "eligible": exclusion is None, "excluded_reason": exclusion,
                              "endpoint_mean_luminance": darkness}
        if region and exclusion is None:
            worst_sx, worst_sy, r_min, r_max = worst_chord_scale_spreads(region, c)
            worst_by_target: dict[str, float] = {}
            axis_robust: dict[str, bool] = {}
            axis_worst_width: dict[str, float] = {}
            for axis, targets_on_axis in axis_targets.items():
                spread = worst_sx if axis == "horizontal" else worst_sy
                widths = []
                all_evidence = bool(targets_on_axis)
                for t in targets_on_axis:
                    w = t["span_px"] * spread
                    worst_by_target[t["id"]] = w
                    widths.append(w)
                    if not target_assess[t["id"]]["evidence_ok"]:
                        all_evidence = False
                axis_worst_width[axis] = max(widths) if widths else 0.0
                axis_robust[axis] = bool(targets_on_axis and all_evidence
                                          and axis_worst_width[axis] <= gate + 1e-9)
            ev.update({
                "return_length_range_mm": [round(r_min, 4), round(r_max, 4)],
                "worst_scale_sx_mm_per_px": round(worst_sx, 7),
                "worst_scale_sy_mm_per_px": round(worst_sy, 7),
                "worst_width_h_mm": round(axis_worst_width["horizontal"], 4) if axis_targets["horizontal"] else None,
                "worst_width_v_mm": round(axis_worst_width["vertical"], 4) if axis_targets["vertical"] else None,
                "worst_width_by_target": {tid: round(w, 4) for tid, w in worst_by_target.items()},
                "h_robust": axis_robust["horizontal"],
                "v_robust": axis_robust["vertical"],
            })
        else:
            ev.update({"return_length_range_mm": None, "worst_width_h_mm": None,
                        "worst_width_v_mm": None, "worst_width_by_target": {},
                        "h_robust": False, "v_robust": False})
        ev["covers"] = [ax for ax, ok in (("horizontal", ev.get("h_robust")), ("vertical", ev.get("v_robust"))) if ok]
        evaluations.append(ev)
        candidate_rows.append({
            "id": c["id"], "label": c["label"],
            "points": json_points(c["points"]),
            "pixels": round(math.hypot(c["dx_px"], c["dy_px"]), 2),
            "eligible": ev["eligible"], "excluded_reason": exclusion or None,
            "return_range_mm": ev.get("return_length_range_mm"),
            "worst_width_h_mm": ev.get("worst_width_h_mm"),
            "worst_width_v_mm": ev.get("worst_width_v_mm"),
            "covers_after_return": ", ".join(ev["covers"]) or None,
            "chosen": False,
        })

    assignment = _choose_assignment(evaluations, target_assess, gate, contradiction is not None)
    for row in candidate_rows:
        if assignment.get("chosen_candidate_id") == row["id"]:
            row["chosen"] = True

    commitment_rows = _commitment_rows(target_assess, evaluations, assignment, gate)

    status = _overall_status(spec, adopted, region, contradiction, assignment)
    report = {
        "title": "Section scale pair cross-check & clamp assignment",
        "status": status,
        "statistics": {
            "rulers_tested": len(spec["rulers"]),
            "rulers_adopted": len(adopted),
            "rulers_excluded": len(excluded),
            "feasible_pair_region": bool(region),
            "sampled_pairs": len(pair_samples),
            "targets": len(spec["targets"]),
            "targets_signable_now": sum(1 for r in target_rows if r["signable_now"]),
            "clamp_candidates": len(spec["clamp_candidates"]),
            "clamp_eligible": sum(1 for e in evaluations if e["eligible"]),
            "width_gate_mm": gate,
            "chosen_candidate": assignment.get("chosen_candidate_id"),
            "promised_axes": ",".join(assignment.get("promise", [])) or None,
        },
        "scale_domain_mm_per_px": spec["scale_domain"],
        "ruler_rows": ruler_rows,
        "excluded_rulers": excluded,
        "pair_compatibility": pair_compat,
        "feasible_pairs": feasible_pairs,
        "target_rows": target_rows,
        "candidate_rows": candidate_rows,
        "commitment_rows": commitment_rows,
        "assignment": assignment,
        "contradiction": contradiction,
        "old_endpoint_guard": {
            "old_order_endpoints": spec["old_order_endpoints"],
            "match_tolerance_px": spec["endpoint_match_tol_px"],
            "excluded_candidates": [e["id"] for e in evaluations if not e["eligible"] and e["excluded_reason"]],
        },
        "decision": {
            "usable": status not in ("contradiction", "incomplete_evidence"),
            "reason": assignment.get("reason") or ("Contradiction retained; no order issued." if contradiction else "Analysis complete."),
        },
        "legend": ("Lengths use one shared pair (sx, sy): dx*sx and dy*sy combined by a right angle. "
                   "The clamp choice is the single pair of black in-situ positions whose every possible "
                   "return reading keeps each promised hole distance inside the 0.10 mm interval gate."),
        "_spec": spec,
        "_region_uv": region,
        "_evaluations": evaluations,
        "_target_assess": {k: {"evidence_ok": v["evidence_ok"]} for k, v in target_assess.items()},
    }
    return report


def _all_constraint_hps(adopted, u0, u1, v0, v1) -> list[HalfPlane]:
    hps = box_halfplanes(u0, u1, v0, v1)
    for r in adopted:
        hps.extend(ruler_halfplanes(r))
    return hps


def target_evidence_ok_for_axis(target_assess: Mapping[str, Any], axis: str) -> bool:
    return any(v["spec"]["axis"] == axis and v["evidence_ok"] for v in target_assess.values())


def _minimal_conflict(adopted, u0, u1, v0, v1) -> list[str]:
    """Inclusion-minimal subset of adopted rulers with an empty shared region."""
    ids = [r["id"] for r in adopted]
    if not adopted:
        return []

    def feasible(subset):
        hps = box_halfplanes(u0, u1, v0, v1)
        for r in subset:
            hps.extend(ruler_halfplanes(r))
        return bool(intersect_region(hps, u0, u1, v0, v1))

    remaining = list(adopted)
    changed = True
    while changed and len(remaining) > 1:
        changed = False
        for r in list(remaining):
            trial = [x for x in remaining if x is not r]
            if not feasible(trial):
                remaining = trial
                changed = True
                break
    return [r["id"] for r in remaining]


def json_points(points):
    return [list(p) for p in points]


def _choose_assignment(evaluations, target_assess, gate, contradiction) -> dict[str, Any]:
    if contradiction:
        return {
            "chosen_candidate_id": None, "chosen": None, "promise": [],
            "reason": "No shared conversion pair exists; the clamp assignment is withheld until the ruler evidence is reconciled.",
            "criterion": "No assignment while the scale contradiction is open.",
        }
    eligible = [e for e in evaluations if e["eligible"]]
    if not eligible:
        return {
            "chosen_candidate_id": None, "chosen": None, "promise": [],
            "reason": "No eligible black in-situ clamp pair: every candidate is an old ruler endpoint or lacks original evidence.",
            "criterion": "Choose one pair of current black in-situ positions; old opening-ruler ends are forbidden witnesses.",
        }

    def score(e: Mapping[str, Any]):
        covers = e.get("covers", [])
        margins = []
        for axis, width_key in (("horizontal", "worst_width_h_mm"), ("vertical", "worst_width_v_mm")):
            if axis in covers and e.get(width_key) is not None:
                margins.append(gate - float(e[width_key]))
        min_margin = min(margins) if margins else -1e9
        span = math.hypot(float(e["dx_px"]), float(e["dy_px"]))
        # Prefer more axes, then larger worst-case margin, then longer clamp span,
        # then deterministic id order.
        return (len(covers), min_margin, span, -_id_rank(e["id"]))

    ranked = sorted(eligible, key=score, reverse=True)
    best = ranked[0]
    promise = list(best.get("covers", []))
    chosen = {
        "candidate_id": best["id"], "label": best["label"], "points": best["points"],
        "pixel_delta_xy": [round(best["dx_px"], 3), round(best["dy_px"], 3)],
        "clamp_pixel_length": round(math.hypot(best["dx_px"], best["dy_px"]), 2),
        "possible_return_length_mm": best.get("return_length_range_mm"),
        "instruction": (
            f"Clamp the independent ruler between the two black in-situ positions "
            f"{best['id']} ({best['label']}) at pixel {best['points'][0]} and {best['points'][1]} "
            "on the original grid; photograph the same grid again with both ends visible and report "
            "the single both-end actual length from the work card."
        ),
    }
    reasons = []
    if len(promise) == 2:
        reasons.append("This one clamp pair robustly covers BOTH hole distances: every compatible return reading keeps each interval within the gate.")
    elif len(promise) == 1:
        axis_cn = "横向 (horizontal)" if promise[0] == "horizontal" else "竖向 (vertical)"
        reasons.append(f"This clamp guarantees the {axis_cn} hole distance can be signed after the return; the other axis cannot be promised from this assignment.")
    else:
        reasons.append("No candidate guarantees a gated distance under every compatible return reading; no signature commitment can be made.")
    return {
        "chosen_candidate_id": best["id"],
        "chosen": chosen,
        "promise": promise,
        "candidate_ranking": [
            {"id": e["id"], "covers": e.get("covers", []),
             "worst_width_h_mm": e.get("worst_width_h_mm"), "worst_width_v_mm": e.get("worst_width_v_mm"),
             "rank_score": [score(e)[0], round(score(e)[1], 5)]}
            for e in ranked
        ],
        "reason": " ".join(reasons),
        "criterion": ("For each candidate, sweep every return length its segment could report over the "
                      "original feasible pair region; a target axis is promised only when its post-return "
                      "interval width stays <= the gate for ALL such readings."),
    }


def _id_rank(value: str) -> int:
    digits = "".join(ch for ch in str(value) if ch.isdigit())
    return int(digits) if digits else 0


def _commitment_rows(target_assess, evaluations, assignment, gate) -> list[dict[str, Any]]:
    rows = []
    chosen_id = assignment.get("chosen_candidate_id")
    chosen_eval = next((e for e in evaluations if e["id"] == chosen_id), None)
    for tid, assess in target_assess.items():
        t = assess["spec"]
        row = assess["row"]
        axis = t["axis"]
        promised = axis in assignment.get("promise", [])
        worst = None
        if chosen_eval is not None:
            by_target = chosen_eval.get("worst_width_by_target") or {}
            worst = by_target.get(tid)
            if worst is None:
                worst = chosen_eval.get("worst_width_h_mm" if axis == "horizontal"
                                        else "worst_width_v_mm")
        missing = []
        if not assess["evidence_ok"]:
            missing.append("original evidence at both target points")
        if row["interval_width_mm"] is not None and row["interval_width_mm"] > gate + 1e-9:
            missing.append(f"original interval width {row['interval_width_mm']} mm > {gate:g}")
        if worst is not None and worst > gate + 1e-9:
            missing.append(f"worst post-return width {worst} mm > {gate:g} under this clamp")
        if chosen_eval is None:
            missing.append("no eligible clamp assignment")
        rows.append({
            "target_id": tid, "axis": axis, "label": t["label"],
            "original_interval_mm": [row["interval_min_mm"], row["interval_max_mm"]],
            "original_width_mm": row["interval_width_mm"],
            "signable_from_original": row["signable_now"],
            "promised_after_return": promised,
            "worst_post_return_width_mm": worst,
            "gate_mm": gate,
            "can_commit": bool(promised and not (worst is not None and worst > gate + 1e-9) and assess["evidence_ok"]),
            "what_is_missing": "; ".join(missing) or None,
        })
    return rows


def _overall_status(spec, adopted, region, contradiction, assignment) -> str:
    if not spec["rulers"]:
        return "incomplete_evidence"
    if len(adopted) < 2 and not region:
        return "incomplete_evidence"
    if contradiction is not None:
        return "contradiction"
    if not spec["targets"]:
        return "scale_ready_no_targets"
    if not assignment.get("chosen_candidate_id"):
        return "no_eligible_clamp"
    if assignment.get("promise"):
        return "assignment_committed"
    return "assignment_no_commitment"


# ---------------------------------------------------------------------------
# Phase 2: return-clamp verification
# ---------------------------------------------------------------------------

def verify_return(raw_spec: Mapping[str, Any], return_input: Mapping[str, Any], frame: Any = None
                  ) -> dict[str, Any]:
    """Check the single external clamp reading against the saved assignment.

    Only the two positions assigned in phase 1 are accepted; both ends need
    return-photo witness.  The reported length is one number (the work card
    writes the two-end actual length once, never a second axis reading).
    """
    spec = normalize_spec(raw_spec)
    initial = analyze_order(spec, frame=None)
    assignment = initial["assignment"]
    chosen_id = assignment.get("chosen_candidate_id")
    if not chosen_id:
        return {"title": "Section clamp return verification", "status": "no_assignment",
                "decision": {"usable": False, "reason": "No clamp assignment was saved for this order."},
                "witness_rows": [], "verified_axes": []}

    reported = value_range(return_input.get("length_mm"), "Reported clamp length (mm)", 0.02, 6000)
    reported_id = str(return_input.get("candidate_id", return_input.get("assigned_id", chosen_id)))
    end_witness = return_input.get("end_witness", {}) or {}
    # end_witness may be {"0": true, "1": true} or [true, true] or a list of objects.
    witness_flags = _witness_flags(end_witness)
    photos = return_input.get("witness_photos", []) or []
    note = str(return_input.get("note", ""))[:500]

    chosen = next(c for c in spec["clamp_candidates"] if c["id"] == chosen_id)
    witness_rows = [
        {"end": 0, "position": chosen["points"][0], "witnessed": bool(witness_flags[0]),
         "return_photo": _photo_ref(photos, 0)},
        {"end": 1, "position": chosen["points"][1], "witnessed": bool(witness_flags[1]),
         "return_photo": _photo_ref(photos, 1)},
    ]
    missing_ends = [f"end {r['end'] + 1} @ {r['position']}" for r in witness_rows if not r["witnessed"]]

    if reported_id != chosen_id:
        return {
            "title": "Section clamp return verification",
            "status": "wrong_positions",
            "decision": {"usable": False,
                         "reason": f"Return was measured at candidate {reported_id}; only the assigned pair {chosen_id} is recognised. Same-length readings at other positions cannot verify this order."},
            "assigned_candidate_id": chosen_id, "reported_candidate_id": reported_id,
            "witness_rows": witness_rows, "missing_evidence": missing_ends,
            "verified_axes": [],
        }

    if missing_ends:
        return {
            "title": "Section clamp return verification",
            "status": "awaiting_supplement",
            "decision": {"usable": False,
                         "reason": "Both assigned ends must have return-photo witness; missing end(s) stay pending and do not enter the conversion."},
            "assigned_candidate_id": chosen_id, "reported_length_mm": reported,
            "witness_rows": witness_rows, "missing_evidence": missing_ends,
            "verified_axes": [],
        }

    # Rebuild the original feasible polygon from adopted rulers only.
    s0, s1 = spec["scale_domain"]
    u0 = v0 = s0 * s0
    u1 = v1 = s1 * s1
    adopted = [r for r in spec["rulers"] if r["adopt"] and r["both_ends_photo"]]
    hps = box_halfplanes(u0, u1, v0, v1)
    for r in adopted:
        hps.extend(ruler_halfplanes(r))
    region = intersect_region(hps, u0, u1, v0, v1)
    if not region:
        return {"title": "Section clamp return verification", "status": "original_contradiction",
                "decision": {"usable": False, "reason": "The original rulers retain no shared pair; the return cannot repair a contradiction."},
                "assigned_candidate_id": chosen_id, "witness_rows": witness_rows, "verified_axes": []}

    alpha = chosen["dx_px"] ** 2
    beta = chosen["dy_px"] ** 2
    rho = reported ** 2
    tol_mm = spec["return_length_tolerance_mm"]
    tol_rho = 2.0 * reported * tol_mm if tol_mm > 0 else 1e-7
    # Refined set: original region intersected with the clamp reading band.
    refined_hps = list(hps) + [HalfPlane(alpha, beta, rho + tol_rho, "return_hi"),
                               HalfPlane(-alpha, -beta, -(rho - tol_rho), "return_lo")]
    refined = intersect_region(refined_hps, u0, u1, v0, v1)

    qs = [alpha * u + beta * v for u, v in region]
    r_min, r_max = math.sqrt(min(qs)), math.sqrt(max(qs))
    supports_original = bool(refined) and (r_min - tol_mm - 1e-6 <= reported <= r_max + tol_mm + 1e-6)
    if not supports_original:
        return {
            "title": "Section clamp return verification",
            "status": "return_incompatible",
            "decision": {"usable": False,
                         "reason": f"Reported {reported:.3f} mm is outside the {r_min:.3f}..{r_max:.3f} mm range the original conversions allow for this assigned pair; it supports no original scale pair."},
            "assigned_candidate_id": chosen_id, "reported_length_mm": reported,
            "compatible_return_range_mm": [round(r_min, 4), round(r_max, 4)],
            "witness_rows": witness_rows, "missing_evidence": [], "verified_axes": [],
        }

    if not refined:
        # Exact equality may collapse to a chord that clipping represents poorly;
        # fall back to the chord endpoints directly.
        ends = chord_endpoints(region, alpha, beta, rho)
        refined = ends if len(ends) >= 2 else region

    if len(refined) >= 3:
        refined_samples = sample_region(refined, refined_hps, s0, s1, limit=260)
    else:
        # Degenerate chord/segment: sample points along it and map to (sx, sy).
        ends = refined if len(refined) == 2 else chord_endpoints(region, alpha, beta, rho)
        refined_samples = []
        if len(ends) >= 2:
            for i in range(121):
                t = i / 120
                u = ends[0][0] + t * (ends[1][0] - ends[0][0])
                v = ends[0][1] + t * (ends[1][1] - ends[0][1])
                refined_samples.append({"sx": round(math.sqrt(max(u, 0.0)), 6),
                                        "sy": round(math.sqrt(max(v, 0.0)), 6),
                                        "u": round(u, 6), "v": round(v, 6)})
    axis_rows = []
    verified_axes = []
    for t in spec["targets"]:
        lo, hi, width = distance_interval(refined, t["span_px"], t["axis"])
        promised = t["axis"] in assignment.get("promise", [])
        evidence_ok = bool(t["both_points_evidence"])
        fulfilled = bool(promised and evidence_ok and width <= spec["width_gate_mm"] + 1e-9)
        signed = None
        if fulfilled:
            nominal = (lo + hi) / 2.0
            signed = {"range_mm": [round(lo, 4), round(hi, 4)], "width_mm": round(width, 4),
                      "nominal_mm": round(nominal, 3), "signed_value_mm": round(nominal, 2)}
            verified_axes.append(t["id"])
        axis_rows.append({
            "target_id": t["id"], "axis": t["axis"], "label": t["label"],
            "credible_range_mm": [round(lo, 4), round(hi, 4)],
            "interval_width_mm": round(width, 4),
            "gate_mm": spec["width_gate_mm"],
            "promised": promised,
            "evidence_ok": evidence_ok,
            "fulfilled_signature": fulfilled,
            "signed": signed,
            "signature_allowed": fulfilled,
            "note": ("Signed from the same refined shared pair." if fulfilled else
                     "Credible range only; do not sign this axis with the old uniform mm/px ratio."),
        })

    missing_evidence = list(missing_ends)
    status = "verified_signed" if verified_axes else "verified_range_only"
    report = {
        "title": "Section clamp return verification",
        "status": status,
        "statistics": {
            "assigned_candidate": chosen_id,
            "reported_length_mm": round(reported, 4),
            "original_return_range_mm": [round(r_min, 4), round(r_max, 4)],
            "refined_pairs_sampled": len(refined_samples),
            "axes_fulfilled": len(verified_axes),
            "missing_end_count": len(missing_evidence),
            "width_gate_mm": spec["width_gate_mm"],
        },
        "assigned_choice": assignment.get("chosen"),
        "actual_ruler": {"candidate_id": chosen_id, "points": chosen["points"],
                         "reported_length_mm": reported, "single_reported_number": True,
                         "witness_rows": witness_rows, "note": note},
        "witness_rows": witness_rows,
        "refined_pair_region": {
            "polygon_uv": [[round(u, 6), round(v, 6)] for u, v in refined],
            "samples": refined_samples,
        },
        "axis_rows": axis_rows,
        "missing_evidence": missing_evidence,
        "decision": {
            "usable": bool(verified_axes),
            "reason": (f"Return length supports the original conversion; fulfilled signatures: {', '.join(verified_axes)}."
                       if verified_axes else
                       "Return supports an original pair, but no promised axis meets the 0.10 mm gate on the refined pairs; only credible ranges are listed."),
        },
        "legend": ("Only the assigned two black positions with both-end return witnesses enter the conversion. "
                   "The reported length is one number; both axes are re-evaluated with the same refined (sx, sy) pair set."),
        "_spec": spec,
        "_refined_region": refined,
    }
    return report


def _witness_flags(end_witness: Any) -> list[bool]:
    if isinstance(end_witness, Mapping):
        return [bool(end_witness.get("0", end_witness.get("end_0", end_witness.get("first", False)))),
                bool(end_witness.get("1", end_witness.get("end_1", end_witness.get("second", False))))]
    if isinstance(end_witness, Sequence) and not isinstance(end_witness, (str, bytes)):
        flags = []
        for item in end_witness[:2]:
            if isinstance(item, Mapping):
                flags.append(bool(item.get("witnessed", item.get("ok", item.get("photo", False)))))
            else:
                flags.append(bool(item))
        while len(flags) < 2:
            flags.append(False)
        return flags
    return [bool(end_witness), bool(end_witness)]


def _photo_ref(photos: Any, index: int) -> Any:
    if isinstance(photos, Sequence) and not isinstance(photos, (str, bytes)) and index < len(photos):
        item = photos[index]
        if isinstance(item, Mapping):
            return {"name": item.get("name"), "sha256": item.get("sha256")}
        return str(item)[:160]
    return None


def rounded(value: float | None, digits: int = 4) -> float | None:
    return round(float(value), digits) if value is not None and math.isfinite(value) else None

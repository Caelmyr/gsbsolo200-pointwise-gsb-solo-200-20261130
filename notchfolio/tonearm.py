"""Tonearm alignment workstation: original plate bands, mounting marks and factory gauge rules.

The original photograph uses one millimetre per pixel with the platter centre at
(158, 158).  The workstation:

* reads the continuous red vocal band (right of centre) and blue string band
  (above centre) directly from the supported plate pixels;
* converts the copper mounting hole and angle tooth into overhang and offset;
* checks the tracking distortion ``10000 * |sin(theta - beta)| / r`` over every
  radius the adopted bands occupy;
* decodes the two directionless factory gauge rows and solves the unsigned
  angle readings for the common (overhang, offset) they imply;
* accepts only when every compliant reading protects the adopted bands, holds
  when evidence is missing or ambiguous, and rejects on any hard conflict.
"""
from dataclasses import dataclass
from math import floor

import numpy as np

from .frame import Frame, Scene
from .values import InputError, integer, member, rounded

# Fixed original-plate layout (pixels; scale is one millimetre per pixel).
CENTRE_X = 158
CENTRE_Y = 158
PIVOT_DISTANCE_MM = 215.0
HOLE_ROW = 50
TOOTH_ROW = 78
HOLE_X_BASE = 340.0
TOOTH_X_BASE = 340.0
HOLE_PITCH = 5.0          # pixels per overhang millimetre
TOOTH_PITCH = 16.0        # pixels per offset degree
TOOTH_OFFSET_DEG = 18.0
# Half a pixel of tolerance when comparing a solved mount with the plate marks.
HOLE_QUANT_MM = 1.0 / HOLE_PITCH
TOOTH_QUANT_DEG = 1.0 / TOOTH_PITCH
GREEN_ROW = 108
GAUGE_ROWS = (180, 225)
GAUGE_FIRST_X = 342
GAUGE_PITCH = 3
MAX_GAUGE_MARKS = 50      # reading grid kept inside the supported detector width
RULE_SCAN_ROWS = 1        # rows above and below the nominal row that count as the track

# Factory long-slot adjustment ranges.
OVERHANG_MIN, OVERHANG_MAX = 12.0, 20.0
OFFSET_MIN, OFFSET_MAX = 20.0, 24.0

# Guaranteed distortion limits per adopted band.
VOCAL_LIMIT = 2.0
STRING_LIMIT = 3.0
GUARANTEE_OPTIONS = ("both", "vocal", "strings")

# Procedural sheet palette (strong channel separation, all gaps above 60).
PAPER_RGB = (214, 208, 196)
RED_RGB = (206, 62, 50)
BLUE_RGB = (52, 74, 210)
COPPER_RGB = (184, 112, 44)
GREEN_RGB = (44, 188, 60)


# ---------------------------------------------------------------------------
# Colour classification and continuous-band scanning
# ---------------------------------------------------------------------------

def _channel_pixel(rgb, valid, x, y):
    height, width = valid.shape
    if not (0 <= x < width and 0 <= y < height) or not valid[y, x]:
        return None
    return rgb[y, x].astype(int)


def _indicated(rgb_values, channel, gap):
    if rgb_values is None:
        return None
    return int(rgb_values[channel]) - max(v for i, v in enumerate(rgb_values) if i != channel) >= gap


def _row_colour_pixels(frame, row, channel, gap):
    """Return columns on the nominal row (plus/minus one scan row) that read as the colour."""
    height, width = frame.shape
    columns = set()
    for y in range(max(0, row - RULE_SCAN_ROWS), min(height, row + RULE_SCAN_ROWS + 1)):
        for x in range(width):
            if _indicated(_channel_pixel(frame.rgb, frame.valid, x, y), channel, gap):
                columns.add(x)
    return sorted(columns)


def _line_colour_positions(frame, fixed_index, along_rows, channel, gap):
    """Indicated positions on one horizontal row (along_rows=False) or vertical column."""
    height, width = frame.shape
    positions = []
    if along_rows:
        for y in range(height):
            pixel = _channel_pixel(frame.rgb, frame.valid, fixed_index, y)
            if _indicated(pixel, channel, gap):
                positions.append(y)
    else:
        for x in range(width):
            pixel = _channel_pixel(frame.rgb, frame.valid, x, fixed_index)
            if _indicated(pixel, channel, gap):
                positions.append(x)
    return positions


def _first_run(positions, scan_start, scan_end, step):
    """First consecutive-position run met when scanning from the centre outward."""
    run_start = None
    previous = None
    for position in range(scan_start, scan_end, step):
        present = position in positions
        if present and run_start is None:
            run_start = position
        if run_start is not None and not present:
            return run_start, previous
        previous = position
    if run_start is None:
        return None
    return run_start, previous


def read_band(frame, channel, gap, label):
    if channel == 0:  # red vocal band: look right from the centre along the centre row
        positions = set(_line_colour_positions(frame, CENTRE_Y, False, channel, gap))
        first_pos, last_pos = _first_run(positions, CENTRE_X + 1, frame.shape[1], 1)
        if first_pos is None:
            raise InputError(f"The {label} band has no continuous red groove to the right of the platter centre.")
        return {
            "axis": "x", "read_row": CENTRE_Y, "read_column": CENTRE_X, "direction": "right",
            "first_x": first_pos, "last_x": last_pos,
            "first_radius_mm": rounded(first_pos - CENTRE_X),
            "last_radius_mm": rounded(last_pos - CENTRE_X),
            "continuous_pixels": last_pos - first_pos + 1,
        }
    # blue string band: look upward from the centre along the centre column;
    # the first pixel met is the inner (small-radius) end
    positions = set(_line_colour_positions(frame, CENTRE_X, True, channel, gap))
    inner_y, outer_y = _first_run(positions, CENTRE_Y - 1, -1, -1)
    if inner_y is None:
        raise InputError(f"The {label} band has no continuous blue groove above the platter centre.")
    return {
        "axis": "y", "read_row": CENTRE_Y, "read_column": CENTRE_X, "direction": "up",
        "first_y": outer_y, "last_y": inner_y,
        "first_radius_mm": rounded(CENTRE_Y - inner_y),
        "last_radius_mm": rounded(CENTRE_Y - outer_y),
        "continuous_pixels": inner_y - outer_y + 1,
    }


# ---------------------------------------------------------------------------
# Single copper / green marks
# ---------------------------------------------------------------------------

def _read_single_mark(frame, row, channel, gap, label):
    columns = _row_colour_pixels(frame, row, channel, gap)
    if not columns:
        raise InputError(f"The {label} mark is missing from the original plate.")
    centre_x = float(np.mean(columns))
    return {
        "row": row,
        "pixel_columns": [int(x) for x in columns],
        "centre_x": rounded(centre_x, 3),
        "supported": True,
    }


def read_plate_marks(frame, gap):
    hole = _read_single_mark(frame, HOLE_ROW, 0, gap, "copper mounting hole")
    tooth = _read_single_mark(frame, TOOTH_ROW, 0, gap, "copper offset tooth")
    overhang = (hole["centre_x"] - HOLE_X_BASE) / HOLE_PITCH
    offset = TOOTH_OFFSET_DEG + (tooth["centre_x"] - TOOTH_X_BASE) / TOOTH_PITCH
    for value, bounds, label in (
        (overhang, (OVERHANG_MIN, OVERHANG_MAX), "mounting overhang"),
        (offset, (OFFSET_MIN, OFFSET_MAX), "offset angle"),
    ):
        if not (bounds[0] <= value <= bounds[1]):
            raise InputError(
                f"The {label} reading {value:.3f} lies outside the factory slot range {bounds[0]:g} to {bounds[1]:g}."
            )
    return hole, tooth, float(overhang), float(offset)


def read_gauge_radii(frame, gap):
    """Two separate green locators on one row encode the two gauge rule radii."""
    columns = _row_colour_pixels(frame, GREEN_ROW, 1, gap)
    groups = []
    for x in columns:
        if groups and x <= groups[-1][-1] + 1:
            groups[-1].append(x)
        else:
            groups.append([x])
    if len(groups) != 2:
        raise InputError(f"The original plate must show exactly two green gauge locators on row y={GREEN_ROW}.")
    positions = []
    for group in groups:
        centre_x = float(np.mean(group))
        positions.append({
            "row": GREEN_ROW,
            "pixel_columns": [int(x) for x in group],
            "centre_x": rounded(centre_x, 3),
            "radius_mm": rounded(centre_x - HOLE_X_BASE, 3),
        })
    positions.sort(key=lambda item: item["radius_mm"])
    return positions


# ---------------------------------------------------------------------------
# Geometry engine
# ---------------------------------------------------------------------------

def beta_degrees(radius, overhang, pivot_distance=PIVOT_DISTANCE_MM):
    """Acute angle between the arm rod and the groove tangent at the stylus."""
    length = pivot_distance + overhang
    cos_phi = (length * length + radius * radius - pivot_distance * pivot_distance) / (2.0 * length * radius)
    cos_phi = min(1.0, max(-1.0, cos_phi))
    return abs(90.0 - float(np.degrees(np.arccos(cos_phi))))


def beta_matrix(radii, overhangs):
    radii = np.asarray(radii, dtype=float)
    overhangs = np.asarray(overhangs, dtype=float)
    length = PIVOT_DISTANCE_MM + overhangs[:, None]
    cos_phi = (length * length + radii[None, :] ** 2 - PIVOT_DISTANCE_MM ** 2) / (
        2.0 * length * radii[None, :]
    )
    return np.abs(90.0 - np.degrees(np.arccos(np.clip(cos_phi, -1.0, 1.0))))


def band_worst(radii, betas, offset):
    """Worst distortion and its radius for one offset over a precomputed beta row/grid."""
    values = 10000.0 * np.abs(np.sin(np.radians(offset - betas))) / radii
    index = int(np.argmax(values))
    return float(values.flat[index]), float(np.asarray(radii).flat[index])


def round_half_up(value):
    return int(floor(float(value) + 0.5))


def expected_count(radius, overhang, offset):
    delta = abs(offset - beta_degrees(radius, overhang))
    return round_half_up(delta / 0.1), rounded(delta, 4)


# ---------------------------------------------------------------------------
# Factory gauge rows (directionless copper mark counts)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class GaugeRow:
    order: int
    row: int
    radius_mm: float
    observed_count: int | None
    supported_columns: int
    blocked: bool
    stray_columns: tuple


def read_gauge_row(frame, order, row, radius_mm, gap):
    height, width = frame.shape
    supported = 0
    marks = set()
    for y in range(max(0, row - RULE_SCAN_ROWS), min(height, row + RULE_SCAN_ROWS + 1)):
        for x in range(GAUGE_FIRST_X, min(width, GAUGE_FIRST_X + GAUGE_PITCH * MAX_GAUGE_MARKS)):
            if not frame.valid[y, x]:
                continue
            supported += 1
            if _indicated(_channel_pixel(frame.rgb, frame.valid, x, y), 0, gap):
                marks.add(x)
    if supported == 0:
        return GaugeRow(order, row, radius_mm, None, 0, True, ())
    aligned = sorted(x for x in marks if (x - GAUGE_FIRST_X) % GAUGE_PITCH == 0)
    stray = tuple(sorted(marks - set(aligned)))
    return GaugeRow(order, row, radius_mm, len(aligned), supported, False, stray)


def _solve_two_readings(radius_small, delta_small, radius_large, delta_large):
    """Solve beta(r1,h)+s1*d1 == beta(r2,h)+s2*d2 for h, then theta, over sign pairs."""
    candidates = []
    for sign_small in (-1, 1):
        for sign_large in (-1, 1):
            def difference(overhang):
                return (
                    beta_degrees(radius_small, overhang) + sign_small * delta_small
                    - beta_degrees(radius_large, overhang) - sign_large * delta_large
                )

            low, high = OVERHANG_MIN, OVERHANG_MAX
            f_low, f_high = difference(low), difference(high)
            if f_low * f_high > 0:
                continue
            for _ in range(80):
                middle = (low + high) / 2.0
                if difference(middle) * f_low <= 0:
                    high = middle
                else:
                    low = middle
                    f_low = difference(low)
            overhang = (low + high) / 2.0
            offset = beta_degrees(radius_small, overhang) + sign_small * delta_small
            candidates.append((overhang, offset, sign_small, sign_large))
    return candidates


def _plate_match(overhang, offset, plate_overhang, plate_offset):
    return (
        abs(overhang - plate_overhang) <= HOLE_QUANT_MM / 2.0 + 1e-9
        and abs(offset - plate_offset) <= TOOTH_QUANT_DEG / 2.0 + 1e-9
    )


def interpret_gauge(rows, plate_overhang, plate_offset):
    """Turn directionless counts into common (overhang, offset) interpretations."""
    readable = [row for row in rows if row.observed_count is not None]
    interpretations = []
    if len(readable) == 2:
        small, large = readable
        candidates = _solve_two_readings(
            small.radius_mm, small.observed_count * 0.1,
            large.radius_mm, large.observed_count * 0.1,
        )
        for overhang, offset, sign_small, sign_large in candidates:
            in_slots = (
                OVERHANG_MIN <= overhang <= OVERHANG_MAX and OFFSET_MIN <= offset <= OFFSET_MAX
            )
            interpretations.append({
                "sign_inner_radius": sign_small,
                "sign_outer_radius": sign_large,
                "overhang_mm": rounded(overhang, 4),
                "offset_deg": rounded(offset, 4),
                "within_slots": in_slots,
                "matches_plate": bool(in_slots and _plate_match(overhang, offset, plate_overhang, plate_offset)),
            })
    elif len(readable) == 1:
        only = readable[0]
        delta = only.observed_count * 0.1
        # One directionless rule cannot fix the mount on its own; keep only the
        # candidates that would still match the original copper marks.
        for overhang in np.linspace(OVERHANG_MIN, OVERHANG_MAX, 1601):
            base = beta_degrees(only.radius_mm, float(overhang))
            for sign in (-1, 1):
                offset = base + sign * delta
                if not (OFFSET_MIN <= offset <= OFFSET_MAX):
                    continue
                if not _plate_match(float(overhang), offset, plate_overhang, plate_offset):
                    continue
                interpretations.append({
                    "sign_inner_radius": sign,
                    "sign_outer_radius": None,
                    "overhang_mm": rounded(float(overhang), 4),
                    "offset_deg": rounded(offset, 4),
                    "within_slots": True,
                    "matches_plate": True,
                })
    return interpretations


# ---------------------------------------------------------------------------
# Compliance and practical mounting search
# ---------------------------------------------------------------------------

def band_compliance(band, overhang, offset, limit, samples=20001):
    radii = np.linspace(band["first_radius_mm"], band["last_radius_mm"], samples)
    betas = beta_matrix(radii, np.array([overhang]))[0]
    worst, worst_radius = band_worst(radii, betas, offset)
    return {
        "band": band["label"],
        "radius_start_mm": band["first_radius_mm"],
        "radius_end_mm": band["last_radius_mm"],
        "limit": limit,
        "worst_distortion": rounded(worst, 4),
        "worst_radius_mm": rounded(worst_radius, 3),
        "compliant": bool(worst <= limit + 1e-12),
    }


def mounting_search(vocal, strings):
    hole_xs = np.arange(
        int(np.ceil(HOLE_X_BASE + HOLE_PITCH * OVERHANG_MIN)),
        int(np.floor(HOLE_X_BASE + HOLE_PITCH * OVERHANG_MAX)) + 1,
    )
    tooth_xs = np.arange(
        int(np.ceil(TOOTH_X_BASE + TOOTH_PITCH * (OFFSET_MIN - TOOTH_OFFSET_DEG))),
        int(np.floor(TOOTH_X_BASE + TOOTH_PITCH * (OFFSET_MAX - TOOTH_OFFSET_DEG))) + 1,
    )
    overhangs = (hole_xs - HOLE_X_BASE) / HOLE_PITCH
    offsets = TOOTH_OFFSET_DEG + (tooth_xs - TOOTH_X_BASE) / TOOTH_PITCH

    candidates = []
    for band, limit in ((vocal, VOCAL_LIMIT), (strings, STRING_LIMIT)):
        radii = np.linspace(band["first_radius_mm"], band["last_radius_mm"], 4001)
        betas = beta_matrix(radii, overhangs)                                  # (H, R)
        diff = np.radians(offsets[None, :, None] - betas[:, None, :])         # (H, T, R)
        distortion = 10000.0 * np.abs(np.sin(diff)) / radii[None, None, :]
        worst = distortion.max(axis=2)
        candidates.append((worst <= limit + 1e-12, worst, limit))

    vocal_ok, vocal_worst, _ = candidates[0]
    string_ok, string_worst, _ = candidates[1]
    both_ok = vocal_ok & string_ok
    score = np.minimum((VOCAL_LIMIT - vocal_worst) / VOCAL_LIMIT,
                       (STRING_LIMIT - string_worst) / STRING_LIMIT)
    score = np.where(both_ok, score, -np.inf)
    rows = []
    for i, k in np.argwhere(both_ok):
        rows.append({
            "hole_x": int(hole_xs[i]),
            "tooth_x": int(tooth_xs[k]),
            "overhang_mm": rounded(float(overhangs[i]), 3),
            "offset_deg": rounded(float(offsets[k]), 4),
            "vocal_worst": rounded(float(vocal_worst[i, k]), 4),
            "strings_worst": rounded(float(string_worst[i, k]), 4),
            "relative_margin": rounded(float(score[i, k]), 4),
        })
    rows.sort(key=lambda item: item["relative_margin"], reverse=True)
    return rows


def decide(guarantee, vocal_check, string_check, gauge_rows, interpretations):
    band_by_label = {item["band"]: item for item in (vocal_check, string_check)}
    compliant_bands = {label for label, check in band_by_label.items() if check["compliant"]}
    readable = [row for row in gauge_rows if row.observed_count is not None]
    blocked = [row for row in gauge_rows if row.blocked]
    in_slot = [item for item in interpretations if item["within_slots"]]
    plate_matches = [item for item in interpretations if item["matches_plate"]]

    # Segment guarantees come first: an unprotectable adopted band cannot be accepted.
    if guarantee == "both":
        if not {"vocal", "strings"} <= compliant_bands:
            missing = [label for label in ("vocal", "strings") if label not in compliant_bands]
            return "held", "Choose which segment to guarantee this time; the plate setting cannot protect " + " and ".join(missing) + "."
    elif guarantee not in compliant_bands:
        return "rejected", f"The plate setting cannot guarantee the requested {guarantee} segment at any adopted radius."

    # Directionless readings that cannot share one in-slot common mount are hard failures.
    if readable and not in_slot:
        return "rejected", "The factory gauge readings cannot share one overhang and offset inside the long slots."
    if in_slot and not plate_matches:
        return "rejected", "Every in-slot gauge interpretation conflicts with the original copper hole and tooth."

    if blocked:
        labels = ", ".join(f"row y={row.row}" for row in blocked)
        return "held", f"Gauge evidence is missing where the whole track is blocked ({labels}); supplement the factory rule."
    stray = [row for row in gauge_rows if row.stray_columns]
    if stray:
        labels = ", ".join(f"row y={row.row}" for row in stray)
        return "held", f"Copper marks off the three-pixel grid cannot be counted ({labels}); supplement the factory rule."
    if len(readable) < 2:
        return "held", "Only one factory gauge reading is available; supplement the second directionless rule."
    if not plate_matches:
        return "held", "The gauge evidence does not yet confirm the original plate setting; supplement evidence."

    return "accepted", "Every compliant reading protects the adopted segments and both gauge rules confirm the common plate mount."


# ---------------------------------------------------------------------------
# Result planes
# ---------------------------------------------------------------------------

def _planes(frame, vocal, strings, plate_overhang, plate_offset, gap):
    height, width = frame.shape
    main = np.full((height, width), np.nan, dtype=float)
    support = np.zeros((height, width), dtype=bool)
    selection = np.zeros((height, width), dtype=bool)
    uncertain = np.zeros((height, width), dtype=bool)

    for band in (vocal, strings):
        steps = band["continuous_pixels"]
        radii = np.linspace(band["first_radius_mm"], band["last_radius_mm"], steps)
        betas = np.array([beta_degrees(float(r), plate_overhang) for r in radii])
        deviation = np.abs(plate_offset - betas)
        if band["axis"] == "x":
            xs = range(band["first_x"], band["last_x"] + 1)
            for step, x in enumerate(xs):
                y = band["read_row"]
                for yy in range(max(0, y - RULE_SCAN_ROWS), min(height, y + RULE_SCAN_ROWS + 1)):
                    if frame.valid[yy, x]:
                        support[yy, x] = True
                        main[yy, x] = deviation[step]
                        selection[yy, x] = True
                    else:
                        uncertain[yy, x] = True
        else:
            for y in range(band["first_y"], band["last_y"] + 1):
                x = band["read_column"]
                radius = CENTRE_Y - y
                deviation = abs(plate_offset - beta_degrees(float(radius), plate_overhang))
                if frame.valid[y, x]:
                    support[y, x] = True
                    main[y, x] = deviation
                    selection[y, x] = True
                else:
                    uncertain[y, x] = True

    for row in (HOLE_ROW, TOOTH_ROW, GREEN_ROW, *GAUGE_ROWS):
        channel = 1 if row == GREEN_ROW else 0
        for x in range(width):
            for yy in range(max(0, row - RULE_SCAN_ROWS), min(height, row + RULE_SCAN_ROWS + 1)):
                if frame.valid[yy, x] and _indicated(
                    _channel_pixel(frame.rgb, frame.valid, x, yy), channel, gap,
                ):
                    support[yy, x] = True
                    if not np.isfinite(main[yy, x]):
                        main[yy, x] = 0.0
                    selection[yy, x] = True
    return {"main": main, "support": support, "selection": selection, "uncertain": uncertain}


# ---------------------------------------------------------------------------
# Main workstation entry
# ---------------------------------------------------------------------------

def tonearm_alignment(frame, options):
    if abs(frame.metadata.mm_per_pixel - 1.0) > 0.005:
        raise InputError("The tonearm plate must use the original one millimetre per pixel scale.")
    gap = integer(options.get("marker_gap", 60), "Marker colour separation", 1, 240)
    guarantee = member(options.get("guarantee", "both"), GUARANTEE_OPTIONS, "Guaranteed segment")

    vocal = read_band(frame, 0, gap, "red vocal")
    vocal["label"] = "vocal"
    strings = read_band(frame, 2, gap, "blue string")
    strings["label"] = "strings"
    if vocal["first_radius_mm"] >= vocal["last_radius_mm"] or strings["first_radius_mm"] >= strings["last_radius_mm"]:
        raise InputError("Each adopted band needs a continuous radius range with two ends to listen to.")

    hole, tooth, overhang, offset = read_plate_marks(frame, gap)
    gauge_positions = read_gauge_radii(frame, gap)
    gauge_rows = [
        read_gauge_row(frame, index, GAUGE_ROWS[index], gauge_positions[index]["radius_mm"], gap)
        for index in range(2)
    ]

    vocal_check = band_compliance(vocal, overhang, offset, VOCAL_LIMIT)
    string_check = band_compliance(strings, overhang, offset, STRING_LIMIT)
    mounts = mounting_search(vocal, strings)
    interpretations = interpret_gauge(gauge_rows, overhang, offset)

    rule_rows = []
    for row in gauge_rows:
        entry = {
            "order": row.order, "row": row.row, "radius_mm": row.radius_mm,
            "observed_count": row.observed_count, "supported_columns": row.supported_columns,
            "blocked": row.blocked, "stray_columns": list(row.stray_columns),
        }
        if row.observed_count is not None:
            expected, delta = expected_count(row.radius_mm, overhang, offset)
            entry["plate_expected_count"] = expected
            entry["plate_angle_delta_deg"] = delta
            entry["matches_plate_count"] = bool(row.observed_count == expected)
        rule_rows.append(entry)

    status, reason = decide(guarantee, vocal_check, string_check, gauge_rows, interpretations)
    report = {
        "title": "Tonearm alignment workstation",
        "legend": "Reads the original plate bands and copper marks, then verifies the same needle position and offset against both directionless factory rules.",
        "platter_centre_xy": [CENTRE_X, CENTRE_Y],
        "pivot_to_spindle_mm": PIVOT_DISTANCE_MM,
        "bands": [vocal_check, string_check],
        "plate_marks": {
            "mounting_hole": hole,
            "offset_tooth": tooth,
            "overhang_mm": rounded(overhang, 4),
            "offset_deg": rounded(offset, 4),
            "effective_length_mm": rounded(PIVOT_DISTANCE_MM + overhang, 4),
        },
        "gauge_locators": gauge_positions,
        "gauge_rules": rule_rows,
        "gauge_interpretations": interpretations,
        "mounting_options": mounts[:10],
        "guarantee": guarantee,
        "decision": {
            "status": status,
            "usable": status == "accepted",
            "adopted_segments": ["vocal", "strings"] if guarantee == "both" else [guarantee],
            "reason": reason,
        },
        "statistics": {
            "vocal_worst_distortion": vocal_check["worst_distortion"],
            "strings_worst_distortion": string_check["worst_distortion"],
            "joint_mounting_settings": len(mounts),
            "readable_gauge_rules": sum(row.observed_count is not None for row in gauge_rows),
            "blocked_gauge_rules": sum(row.blocked for row in gauge_rows),
        },
    }
    return report, _planes(frame, vocal, strings, overhang, offset, gap)


# ---------------------------------------------------------------------------
# Procedural original plate (exercise fixtures and independent verification)
# ---------------------------------------------------------------------------

def alignment_sheet(
    width=512,
    height=256,
    *,
    vocal_range=(60, 130),
    string_range=(95, 145),
    overhang=16.6,
    offset=22.75,
    gauge_radii=(60.0, 145.0),
    blocked_rows=(),
    shift_small=0,
    shift_large=0,
    stray_marks=(),
    omit_green=False,
):
    """Build a self-consistent procedural tonearm plate and its support mask."""
    chart = np.full((height, width, 3), PAPER_RGB, dtype=np.uint8)
    valid = np.ones((height, width), dtype=bool)

    def paint(x, y, rgb):
        if 0 <= x < width and 0 <= y < height:
            chart[y, x] = rgb

    # Continuous groove bands: red to the right of centre, blue above centre.
    for radius in range(vocal_range[0], vocal_range[1] + 1):
        paint(CENTRE_X + radius, CENTRE_Y, RED_RGB)
    for radius in range(string_range[0], string_range[1] + 1):
        paint(CENTRE_X, CENTRE_Y - radius, BLUE_RGB)

    # Copper mounting marks.
    hole_x = int(round(HOLE_X_BASE + HOLE_PITCH * overhang))
    tooth_x = int(round(TOOTH_X_BASE + TOOTH_PITCH * (offset - TOOTH_OFFSET_DEG)))
    paint(hole_x, HOLE_ROW, COPPER_RGB)
    paint(tooth_x, TOOTH_ROW, COPPER_RGB)

    # Green gauge locators at y = 108 encode the two measured radii.
    if not omit_green:
        for radius in gauge_radii:
            paint(int(round(HOLE_X_BASE + radius)), GREEN_ROW, GREEN_RGB)

    # Directionless copper rule marks, with optional whole-row masking and miscounts.
    shifts = {GAUGE_ROWS[0]: shift_small, GAUGE_ROWS[1]: shift_large}
    for index, row in enumerate(GAUGE_ROWS):
        radius = gauge_radii[index]
        count, _ = expected_count(radius, overhang, offset)
        count = max(0, count + shifts[row])
        for step in range(count):
            paint(GAUGE_FIRST_X + GAUGE_PITCH * step, row, COPPER_RGB)

    # Copper marks deliberately off the three-pixel grid are uncountable noise.
    for x, row in stray_marks:
        paint(x, row, COPPER_RGB)

    for row in blocked_rows:
        lo = max(0, row - RULE_SCAN_ROWS)
        hi = min(height, row + RULE_SCAN_ROWS + 1)
        valid[lo:hi, :] = False

    scene = Scene.read({
        "name": "Procedural tonearm alignment plate",
        "orientation": "upright",
        "light_mode": "reflected",
        "instrument": "tonearm alignment exercise plate",
        "specimen_kind": "ring-stock",
        "specimen_part": "whole-specimen",
        "mm_per_pixel": 1.0,
        "notes": "Procedural plate with continuous red/blue groove bands, copper mount marks and two factory gauge rows.",
    }, synthetic=True)
    return Frame(chart, valid, scene)

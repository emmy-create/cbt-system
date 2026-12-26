"""Validation, serialization, offline box detection, and grading for Hot Area questions (v1.4)."""

from __future__ import annotations

from collections import Counter
from io import BytesIO
import json
import secrets
from typing import Any

from PIL import Image


HOT_AREA_TYPE = "HOT_AREA"
MAX_DETECT_BOXES = 80
MIN_BOX_SIZE = 0.005  # Minimum normalized width/height for manual or detected boxes.


def _new_box_id(used: set[str]) -> str:
    """Generate a random opaque box ID that reveals neither order nor correctness."""
    while True:
        candidate = f"h{secrets.token_hex(4)}"
        if candidate not in used:
            used.add(candidate)
            return candidate


def _clamp01(value: Any, name: str) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Hot Area box {name} must be a number.") from exc
    if num != num:  # NaN check
        raise ValueError(f"Hot Area box {name} must be a valid number.")
    return max(0.0, min(1.0, num))


def validate_and_build_config(
    *,
    boxes: list[Any] | None,
    show_outlines: bool = True,
) -> dict[str, Any]:
    """Validate tutor Hot Area config and return canonical normalized dict."""
    raw_boxes = list(boxes or [])
    if not raw_boxes:
        raise ValueError("Hot Area questions need at least one clickable box.")

    used_ids: set[str] = set()
    clean_boxes: list[dict[str, Any]] = []
    correct_count = 0

    for entry in raw_boxes:
        if not isinstance(entry, dict):
            raise ValueError("Each Hot Area box must be an object with x, y, w, h.")
        x = _clamp01(entry.get("x"), "x")
        y = _clamp01(entry.get("y"), "y")
        w = _clamp01(entry.get("w"), "w")
        h = _clamp01(entry.get("h"), "h")
        if w < MIN_BOX_SIZE or h < MIN_BOX_SIZE:
            raise ValueError("Hot Area boxes are too small.")
        if x + w > 1.0:
            w = max(0.0, 1.0 - x)
        if y + h > 1.0:
            h = max(0.0, 1.0 - y)
        if w < MIN_BOX_SIZE or h < MIN_BOX_SIZE:
            raise ValueError("Hot Area boxes must stay inside the image.")

        is_correct = bool(entry.get("correct", False))
        if is_correct:
            correct_count += 1

        clean_boxes.append(
            {
                "id": _new_box_id(used_ids),
                "x": round(x, 4),
                "y": round(y, 4),
                "w": round(w, 4),
                "h": round(h, 4),
                "correct": is_correct,
            }
        )

    if correct_count < 1:
        raise ValueError("Mark at least one box as correct before saving.")

    return {
        "show_outlines": bool(show_outlines),
        "boxes": clean_boxes,
    }


def parse_config(config_json: str | None) -> dict[str, Any]:
    """Parse a Hot Area question's stored config_json safely."""
    if not config_json:
        return {"show_outlines": True, "boxes": []}
    try:
        parsed = json.loads(config_json)
    except (ValueError, TypeError):
        return {"show_outlines": True, "boxes": []}
    if not isinstance(parsed, dict):
        return {"show_outlines": True, "boxes": []}
    boxes = parsed.get("boxes") if isinstance(parsed.get("boxes"), list) else []
    clean_boxes = [
        {
            "id": str(b["id"]),
            "x": float(b["x"]),
            "y": float(b["y"]),
            "w": float(b["w"]),
            "h": float(b["h"]),
            "correct": bool(b.get("correct", False)),
        }
        for b in boxes
        if isinstance(b, dict) and {"id", "x", "y", "w", "h"}.issubset(b.keys())
    ]
    return {
        "show_outlines": bool(parsed.get("show_outlines", True)),
        "boxes": clean_boxes,
    }


def get_correct_box_ids(config: dict[str, Any]) -> set[str]:
    """Return the set of box IDs marked correct."""
    return {
        str(b["id"])
        for b in config.get("boxes", [])
        if isinstance(b, dict) and b.get("correct") and "id" in b
    }


def get_all_box_ids(config: dict[str, Any]) -> set[str]:
    """Return the set of all valid box IDs."""
    return {
        str(b["id"])
        for b in config.get("boxes", [])
        if isinstance(b, dict) and "id" in b
    }


def serialize_boxes_for_student(config: dict[str, Any]) -> list[dict[str, Any]]:
    """Return clickable boxes with NO 'correct' field."""
    return [
        {
            "id": str(b["id"]),
            "x": round(float(b["x"]), 4),
            "y": round(float(b["y"]), 4),
            "w": round(float(b["w"]), 4),
            "h": round(float(b["h"]), 4),
        }
        for b in config.get("boxes", [])
        if isinstance(b, dict) and {"id", "x", "y", "w", "h"}.issubset(b.keys())
    ]


def parse_selected_ids(answer_json: str | None) -> list[str]:
    """Parse a student's stored selected box ID list."""
    if not answer_json:
        return []
    try:
        parsed = json.loads(answer_json)
    except (ValueError, TypeError):
        return []
    if isinstance(parsed, dict):
        raw = parsed.get("selected_ids")
        if isinstance(raw, list):
            return [str(x) for x in raw if isinstance(x, (str, int))]
        return []
    if isinstance(parsed, list):
        return [str(x) for x in parsed if isinstance(x, (str, int))]
    return []


def validate_student_selected_ids(
    config: dict[str, Any],
    selected_ids: list[str],
) -> list[str]:
    """Validate selected box IDs: must exist in config, deduplicated preserving order."""
    valid_ids = get_all_box_ids(config)
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw_id in selected_ids:
        bid = str(raw_id).strip()
        if not bid:
            continue
        if bid not in valid_ids:
            raise ValueError("Invalid box ID for this question.")
        if bid not in seen:
            seen.add(bid)
            cleaned.append(bid)
    return cleaned


def is_hot_area_correct(config: dict[str, Any], selected_ids: list[str]) -> bool:
    """Return True only if the exact set of correct boxes is selected, otherwise False."""
    correct_ids = get_correct_box_ids(config)
    if not correct_ids:
        return False
    return set(selected_ids) == correct_ids


def _estimate_background_rgb(pixels: list[tuple[int, int, int]], width: int, height: int) -> tuple[int, int, int]:
    """Estimate dominant background colour from image borders and coarse sampling."""
    buckets: Counter[tuple[int, int, int]] = Counter()

    def add_sample(x: int, y: int) -> None:
        r, g, b = pixels[y * width + x]
        # Quantize slightly so JPEG artifacts group into the same background bucket.
        buckets[(r // 8 * 8, g // 8 * 8, b // 8 * 8)] += 1

    step_x = max(1, width // 80)
    step_y = max(1, height // 40)
    for x in range(0, width, step_x):
        add_sample(x, 0)
        add_sample(x, height - 1)
    for y in range(0, height, step_y):
        add_sample(0, y)
        add_sample(width - 1, y)

    if not buckets:
        return (255, 255, 255)
    top = buckets.most_common(1)[0][0]
    return (top[0] + 4, top[1] + 4, top[2] + 4)


def _overlap_merge(boxes: list[list[int]], threshold: float = 0.35) -> list[list[int]]:
    """Merge boxes that overlap significantly or lie mostly inside one another."""
    merged = [b[:] for b in boxes]
    changed = True
    while changed:
        changed = False
        out: list[list[int]] = []
        used = [False] * len(merged)
        for i in range(len(merged)):
            if used[i]:
                continue
            ax0, ay0, ax1, ay1 = merged[i]
            used[i] = True
            for j in range(i + 1, len(merged)):
                if used[j]:
                    continue
                bx0, by0, bx1, by1 = merged[j]
                ix0 = max(ax0, bx0)
                iy0 = max(ay0, by0)
                ix1 = min(ax1, bx1)
                iy1 = min(ay1, by1)
                if ix1 > ix0 and iy1 > iy0:
                    inter = (ix1 - ix0) * (iy1 - iy0)
                    area_a = max(1, (ax1 - ax0) * (ay1 - ay0))
                    area_b = max(1, (bx1 - bx0) * (by1 - by0))
                    if inter / min(area_a, area_b) >= threshold:
                        ax0 = min(ax0, bx0)
                        ay0 = min(ay0, by0)
                        ax1 = max(ax1, bx1)
                        ay1 = max(ay1, by1)
                        used[j] = True
                        changed = True
            out.append([ax0, ay0, ax1, ay1])
        merged = out
    return merged


def _detect_boxes_from_image(img: Image.Image) -> list[dict[str, Any]]:
    """Pure-Python offline detector for icons/buttons on light or dark screenshots."""
    rgb = img.convert("RGB")
    orig_w, orig_h = rgb.size
    if orig_w < 8 or orig_h < 8:
        return []

    max_dim = 800
    scale = min(1.0, max_dim / max(orig_w, orig_h))
    w = max(8, int(round(orig_w * scale)))
    h = max(8, int(round(orig_h * scale)))
    if (w, h) != (orig_w, orig_h):
        rgb = rgb.resize((w, h), Image.Resampling.BILINEAR)

    pixels = list(rgb.get_flattened_data())
    bg_r, bg_g, bg_b = _estimate_background_rgb(pixels, w, h)

    # Foreground mask: colour distance from background OR strong local edge gradient.
    mask = bytearray(w * h)
    color_thresh = 28
    edge_thresh = 26

    for y in range(h):
        row = y * w
        for x in range(w):
            idx = row + x
            r, g, b = pixels[idx]
            dist = abs(r - bg_r) + abs(g - bg_g) + abs(b - bg_b)
            if dist >= color_thresh * 2:
                mask[idx] = 1
                continue
            if x + 1 < w:
                nr, ng, nb = pixels[idx + 1]
                if abs(r - nr) + abs(g - ng) + abs(b - nb) >= edge_thresh * 2:
                    mask[idx] = 1
                    continue
            if y + 1 < h:
                dr, dg, db = pixels[idx + w]
                if abs(r - dr) + abs(g - dg) + abs(b - db) >= edge_thresh * 2:
                    mask[idx] = 1

    # Modest dilation to join strokes inside the same icon/button without merging neighbours.
    dil_r = 2 if max(w, h) >= 320 else 1
    dilated = bytearray(w * h)
    for y in range(h):
        y0 = max(0, y - dil_r)
        y1 = min(h - 1, y + dil_r)
        row = y * w
        for x in range(w):
            if not mask[row + x]:
                continue
            x0 = max(0, x - dil_r)
            x1 = min(w - 1, x + dil_r)
            for yy in range(y0, y1 + 1):
                drow = yy * w
                for xx in range(x0, x1 + 1):
                    dilated[drow + xx] = 1

    # Connected components (iterative DFS stack).
    visited = bytearray(w * h)
    min_side = max(8, int(round(min(w, h) * 0.04)))
    if min_side > 16:
        min_side = 16
    min_area = max(64, int(w * h * 0.0003))
    raw_boxes: list[list[int]] = []

    for y in range(h):
        row = y * w
        for x in range(w):
            start = row + x
            if not dilated[start] or visited[start]:
                continue
            stack = [start]
            visited[start] = 1
            x0 = x1 = x
            y0 = y1 = y
            px_count = 0
            while stack:
                cur = stack.pop()
                cy, cx = divmod(cur, w)
                px_count += 1
                if cx < x0:
                    x0 = cx
                elif cx > x1:
                    x1 = cx
                if cy < y0:
                    y0 = cy
                elif cy > y1:
                    y1 = cy
                if cx > 0:
                    n = cur - 1
                    if dilated[n] and not visited[n]:
                        visited[n] = 1
                        stack.append(n)
                if cx + 1 < w:
                    n = cur + 1
                    if dilated[n] and not visited[n]:
                        visited[n] = 1
                        stack.append(n)
                if cy > 0:
                    n = cur - w
                    if dilated[n] and not visited[n]:
                        visited[n] = 1
                        stack.append(n)
                if cy + 1 < h:
                    n = cur + w
                    if dilated[n] and not visited[n]:
                        visited[n] = 1
                        stack.append(n)

            bw = x1 - x0 + 1
            bh = y1 - y0 + 1
            if bw < min_side or bh < min_side or px_count < min_area:
                continue
            if bw > w * 0.92 and bh > h * 0.92:
                continue
            # Remove tiny inner border padding bias from dilation and add gentle visual padding.
            pad = 2
            bx0 = max(0, x0 - pad)
            by0 = max(0, y0 - pad)
            bx1 = min(w, x1 + 1 + pad)
            by1 = min(h, y1 + 1 + pad)
            raw_boxes.append([bx0, by0, bx1, by1])

    merged = _overlap_merge(raw_boxes, threshold=0.35)

    if len(merged) > MAX_DETECT_BOXES:
        merged.sort(key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), reverse=True)
        merged = merged[:MAX_DETECT_BOXES]

    # Sort top-to-bottom (bucketed by approximate row height) then left-to-right.
    merged.sort(key=lambda b: (b[1] // max(12, h // 12), b[0]))

    used_ids: set[str] = set()
    result: list[dict[str, Any]] = []
    for x0, y0, x1, y1 in merged:
        nx = max(0.0, min(1.0, x0 / w))
        ny = max(0.0, min(1.0, y0 / h))
        nw = max(0.0, min(1.0 - nx, (x1 - x0) / w))
        nh = max(0.0, min(1.0 - ny, (y1 - y0) / h))
        if nw < MIN_BOX_SIZE or nh < MIN_BOX_SIZE:
            continue
        result.append(
            {
                "id": _new_box_id(used_ids),
                "x": round(nx, 4),
                "y": round(ny, 4),
                "w": round(nw, 4),
                "h": round(nh, 4),
                "correct": False,
            }
        )
    return result


def detect_boxes(image_bytes: bytes) -> list[dict[str, Any]]:
    """Decode PNG/JPG bytes and return suggested clickable boxes (normalized 0..1)."""
    with Image.open(BytesIO(image_bytes)) as img:
        return _detect_boxes_from_image(img)

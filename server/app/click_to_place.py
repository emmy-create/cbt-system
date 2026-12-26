"""Validation, serialization, shuffling, and grading helpers for Click-to-Place questions."""

from __future__ import annotations

import json
import secrets
from typing import Any


CLICK_TO_PLACE_TYPE = "CLICK_TO_PLACE"
VALID_CTP_MODES = {"WORDS", "CODE_LINES"}


def _new_box_id(used: set[str]) -> str:
    """Generate a random opaque box ID that reveals neither order nor correctness."""
    while True:
        candidate = f"b{secrets.token_hex(4)}"
        if candidate not in used:
            used.add(candidate)
            return candidate


def _extract_box_text(entry: Any, *, preserve_whitespace: bool) -> str:
    if isinstance(entry, dict):
        raw = str(entry.get("text", ""))
    elif isinstance(entry, str):
        raw = entry
    else:
        raise ValueError("Each Click-to-Place box must be text.")
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    if "\n" in raw:
        raise ValueError("A single Click-to-Place box cannot contain line breaks.")
    return raw if preserve_whitespace else raw.strip()


def normalize_ctp_mode(raw_mode: str | None) -> str:
    mode = (raw_mode or "").strip().upper().replace(" ", "_").replace("-", "_")
    if mode not in VALID_CTP_MODES:
        raise ValueError("Click-to-Place mode must be WORDS or CODE_LINES.")
    return mode


def validate_and_build_config(
    *,
    mode: str | None,
    items: list[Any] | None,
    distractors: list[Any] | None = None,
) -> dict[str, Any]:
    """Validate tutor Click-to-Place input and return canonical config dict."""
    norm_mode = normalize_ctp_mode(mode)
    preserve_ws = norm_mode == "CODE_LINES"

    raw_items = list(items or [])
    if len(raw_items) < 2:
        raise ValueError("Click-to-Place questions need at least 2 answer boxes.")

    used_ids: set[str] = set()
    clean_items: list[dict[str, str]] = []
    for entry in raw_items:
        text_val = _extract_box_text(entry, preserve_whitespace=preserve_ws)
        if text_val.strip() == "":
            raise ValueError("Answer boxes cannot be empty.")
        clean_items.append({"id": _new_box_id(used_ids), "text": text_val})

    clean_distractors: list[dict[str, str]] = []
    for entry in list(distractors or []):
        text_val = _extract_box_text(entry, preserve_whitespace=preserve_ws)
        if text_val.strip() == "":
            continue
        clean_distractors.append({"id": _new_box_id(used_ids), "text": text_val})

    return {
        "mode": norm_mode,
        "items": clean_items,
        "distractors": clean_distractors,
    }


def parse_config(config_json: str | None) -> dict[str, Any]:
    """Parse a question's stored config_json safely."""
    if not config_json:
        return {"mode": "WORDS", "items": [], "distractors": []}
    try:
        parsed = json.loads(config_json)
    except (ValueError, TypeError):
        return {"mode": "WORDS", "items": [], "distractors": []}
    if not isinstance(parsed, dict):
        return {"mode": "WORDS", "items": [], "distractors": []}
    mode = parsed.get("mode", "WORDS")
    items = parsed.get("items") if isinstance(parsed.get("items"), list) else []
    distractors = parsed.get("distractors") if isinstance(parsed.get("distractors"), list) else []
    return {
        "mode": mode if mode in VALID_CTP_MODES else "WORDS",
        "items": items,
        "distractors": distractors,
    }


def parse_placed_ids(answer_json: str | None) -> list[str]:
    """Parse a student's stored placed box ID list."""
    if not answer_json:
        return []
    try:
        parsed = json.loads(answer_json)
    except (ValueError, TypeError):
        return []
    if not isinstance(parsed, list):
        return []
    return [str(x) for x in parsed if isinstance(x, (str, int))]


def get_pool_items_by_id(config: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Map every pool box ID (answer + distractor) to its box dict."""
    mapping: dict[str, dict[str, str]] = {}
    for entry in config.get("items", []):
        if isinstance(entry, dict) and "id" in entry and "text" in entry:
            mapping[str(entry["id"])] = {"id": str(entry["id"]), "text": str(entry["text"])}
    for entry in config.get("distractors", []):
        if isinstance(entry, dict) and "id" in entry and "text" in entry:
            mapping[str(entry["id"])] = {"id": str(entry["id"]), "text": str(entry["text"])}
    return mapping


def get_shuffled_pool_ids(config: dict[str, Any], rng: secrets.SystemRandom) -> list[str]:
    """Return a freshly shuffled list of all box IDs (correct + distractors)."""
    ids = list(get_pool_items_by_id(config).keys())
    if len(ids) > 1:
        rng.shuffle(ids)
    return ids


def validate_student_placed_ids(
    config: dict[str, Any],
    placed_ids: list[str],
) -> list[str]:
    """Validate student placement IDs: all must exist in pool, unique, and within slot count."""
    pool = get_pool_items_by_id(config)
    slot_count = len(config.get("items", []))
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw_id in placed_ids:
        pid = str(raw_id).strip()
        if not pid:
            continue
        if pid not in pool:
            raise ValueError("Invalid box ID for this question.")
        if pid in seen:
            raise ValueError("Each box can only be placed once.")
        seen.add(pid)
        cleaned.append(pid)
    if len(cleaned) > slot_count:
        raise ValueError(f"You can place at most {slot_count} boxes.")
    return cleaned


def is_click_to_place_correct(config: dict[str, Any], placed_ids: list[str]) -> bool:
    """Return True only when all slots match the expected text order and no distractor is used.

    Identical words or code lines among the correct items are interchangeable.
    """
    items = config.get("items", [])
    if not items or len(placed_ids) != len(items):
        return False
    if len(set(placed_ids)) != len(placed_ids):
        return False

    correct_by_id: dict[str, str] = {
        str(item["id"]): str(item["text"])
        for item in items
        if isinstance(item, dict) and "id" in item and "text" in item
    }
    if len(correct_by_id) != len(items):
        return False

    for pid, expected in zip(placed_ids, items):
        if pid not in correct_by_id:
            # Either invalid ID or a distractor (wrong box) was used.
            return False
        if correct_by_id[pid] != str(expected["text"]):
            return False
    return True

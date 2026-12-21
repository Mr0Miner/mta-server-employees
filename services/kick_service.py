"""Kick / FP calculation logic."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

# ---------------------------------------------------------------------------
# Base FP by rank
# ---------------------------------------------------------------------------
BASE_FP_BY_RANK: dict[int, int] = {
    1: 60,
    2: 55,
    3: 45,
    4: 35,
    5: 25,
    6: 15,
}

DEFAULT_BASE_FP = 15  # fallback for ranks 7-9

FW_FP_PER = 15  # +15 per FW

# ---------------------------------------------------------------------------
# Kick reasons (dropdown)
# ---------------------------------------------------------------------------
KICK_REASONS: list[str] = [
    "+3 Day Offline",
    "5/5 Fw",
    "Estefa",
    "Estefa Va Adam Faaliyat",
    "Low Activity",
    "Talash Baraye Kick",
    "Ignoring Faction Rules (Kick Me)",
    "Ignoring Faction Rules (Abuse)",
    "Insalt High Rank",
    "Manual",
]

# ---------------------------------------------------------------------------
# Special conditions — when selected they override rank/FW and set FP directly
# ---------------------------------------------------------------------------
SPECIAL_NONE = "None"

@dataclass(frozen=True)
class SpecialCondition:
    key: str          # internal identifier (used for lookup)
    label: str        # shown in dropdown
    fp: int           # FP when this condition is selected
    blacklist: bool = False
    ban_note: str = ""  # extra note shown in UI (e.g. 3-day ban)

SPECIAL_CONDITIONS: list[SpecialCondition] = [
    SpecialCondition("none",                          "None",                                          0,   False),
    SpecialCondition("insult_leader",                 "Insult to Leader",                              110, True),
    SpecialCondition("insult_admin",                  "Insult to Admin",                               130, True),
    SpecialCondition("absence_3d",                    "Absence > 3 days (no coordination/leave)",      100),
    SpecialCondition("3fw_first_week",                "3 FWs in the first week",                       100),
    SpecialCondition("severe_abuse",                  "Severe Abuse of faction abilities",             100),
    SpecialCondition("severe_insult",                 "Severe/sexual insult to faction players",       100),
    SpecialCondition("resignation_lt_week",            "Resignation < 1 week after joining",            80,  False, "Note: 3-day ban from re-entering"),
    SpecialCondition("kick_during_resignation",        "Kick during resignation review",                100),
]

# lookup by label or key
_SPECIAL_BY_LABEL: dict[str, SpecialCondition] = {c.label: c for c in SPECIAL_CONDITIONS}
_SPECIAL_BY_KEY: dict[str, SpecialCondition] = {c.key: c for c in SPECIAL_CONDITIONS}


def get_special_condition(label_or_key: str) -> Optional[SpecialCondition]:
    if label_or_key in _SPECIAL_BY_LABEL:
        return _SPECIAL_BY_LABEL[label_or_key]
    if label_or_key in _SPECIAL_BY_KEY:
        return _SPECIAL_BY_KEY[label_or_key]
    return None


def calculate_fp(
    rank: int,
    fw_count: int,
    special: Optional[str] = None,
    manual_fp: Optional[int] = None,
) -> tuple[int, str]:
    """Calculate FP and return (fp_value, note).

    Priority:
      1. manual_fp override (if not None)
      2. special condition (if not None/\"None\")
      3. base + fw_modifier
    """
    # Manual override wins over everything
    if manual_fp is not None:
        return manual_fp, ""

    # Special condition overrides rank/FW
    if special and special.strip().lower() not in ("none", ""):
        cond = get_special_condition(special.strip())
        if cond is not None and cond.key != "none":
            note_parts: list[str] = []
            if cond.blacklist:
                note_parts.append("Blacklist")
            if cond.ban_note:
                note_parts.append(cond.ban_note)
            note = " + ".join(note_parts)
            return cond.fp, note

    base = BASE_FP_BY_RANK.get(int(rank), DEFAULT_BASE_FP)
    total = base + int(fw_count) * FW_FP_PER
    return total, ""


def format_kick_form(data: dict) -> str:
    """Build the clipboard text for the filled kick form."""
    # Order matters — produce a clean textual form
    lines: list[str] = []
    lines.append("#Kick")
    lines.append(f"Name: {data.get('name', '-')}")
    lines.append(f"Referral: {data.get('referral', '-')}")
    lines.append(f"Rank: {data.get('rank', '-')}")
    lines.append(f"Faction: {data.get('faction', 'Medic')}")
    lines.append(f"Tedad Fw: {data.get('fw_count', '-')}")
    lines.append(f"Dalil kick: {data.get('kick_reason', '-')}")
    lines.append(f"Tedad FP: {data.get('fp_count', '-')}")
    lines.append(f"Tarikh: {data.get('date', '-')}")
    lines.append(f"Anjam Dahande: {data.get('executed_by', '-')}")
    special = data.get("special_condition", "")
    if special and special.strip().lower() not in ("none", ""):
        lines.append(f"Special Condition: {special}")
        # append blacklist / ban note if any
        cond = get_special_condition(special.strip())
        if cond:
            if cond.blacklist:
                lines.append("Note: Blacklist")
            if cond.ban_note:
                lines.append(f"Note: {cond.ban_note}")
    return "\n".join(lines)

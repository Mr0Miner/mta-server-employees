"""Application-wide constants."""

JOB_POSITIONS = {
    1: "R1 Emdadgar",
    2: "R2 Parastar",
    3: "R3 Sar Parastar",
    4: "R4 Pezeshk Omoomi",
    5: "R5 Pezeshk Motekhases",
    6: "R6 Professor",
    7: "R7 Moavenat Darman",
    8: "R8 Moavenat",
    9: "R9 Modiriat",
}

JOB_POSITION_CHOICES = list(JOB_POSITIONS.items())

DB_NAME = "employees.db"
BACKUPS_DIR = "backups"

THEME_LIGHT = "litera"
THEME_DARK = "darkly"

SHIFT_LOCATIONS = [
    "Pd",
    "FBI",
    "Medic",
    "Seda & Sima",
    "Fish 1",
    "Fish 2",
    "Ad",
    "Taxi",
    "Dadgostari",
    "Gun Shop",
    "Masjed",
    "Civilian",
    "Atash Neshani",
    "Mechanic",
    "Fish 3",
    "Shooti",
]

# Custom user-defined locations (loaded from settings at runtime)
_user_custom_locations: list = []


def get_all_locations() -> list:
    """Return all available locations: defaults + user-defined custom locations."""
    global _user_custom_locations
    seen = set(SHIFT_LOCATIONS)
    result = list(SHIFT_LOCATIONS)
    for loc in _user_custom_locations:
        if loc not in seen:
            seen.add(loc)
            result.append(loc)
    return result


def set_custom_locations(locations: list) -> None:
    """Set the user-defined custom locations."""
    global _user_custom_locations
    _user_custom_locations = list(locations)

# Locations shown only for the "Paziresh" shift type.
SHIFT_PAZIRESH_LOCATIONS = ["Orzhans", "Hq"]

SHIFT_LOCATION_CHOICES = [(loc, loc) for loc in SHIFT_LOCATIONS]

SHIFT_MIN_DURATION = 15
SHIFT_MAX_DURATION = 25

# Havaee shift type has different duration constraints
HAVAEE_SHIFT_MIN_DURATION = 25
HAVAEE_SHIFT_MAX_DURATION = 35

# Shift types - Havaee has no location
SHIFT_TYPES = ("Revive", "Paziresh", "Havaee")

# ---------------------------------------------------------------------------
# Custom rank names (editable from Dashboard via right-click)
# ---------------------------------------------------------------------------
_custom_rank_names: dict[int, str] = {}


def get_rank_name(role: int) -> str:
    """Return the display name for a rank, respecting any custom override."""
    custom = _custom_rank_names.get(int(role)) if isinstance(role, int) else None
    if custom is not None and isinstance(custom, str) and custom.strip():
        return custom.strip()
    return JOB_POSITIONS.get(int(role), str(role)) if isinstance(role, int) else str(role)


def is_custom_rank_name(role: int) -> bool:
    try:
        return int(role) in _custom_rank_names
    except Exception:
        return False


def set_custom_rank_names(mapping: dict) -> None:
    """Replace the custom rank name overrides.

    ``mapping`` is ``{role_int: name_str}``.  Empty / whitespace names are
    dropped (they revert to the default).
    """
    global _custom_rank_names
    cleaned: dict[int, str] = {}
    for k, v in (mapping or {}).items():
        try:
            rk = int(k)
        except Exception:
            continue
        if rk < 1 or rk > 9:
            continue
        name = str(v).strip() if isinstance(v, str) else str(v).strip()
        if not name:
            continue
        if len(name) > 60:
            name = name[:60]
        cleaned[rk] = name
    _custom_rank_names = cleaned


def get_all_rank_names() -> dict[int, str]:
    return {r: get_rank_name(r) for r in JOB_POSITIONS}


def get_custom_rank_names() -> dict[int, str]:
    return dict(_custom_rank_names)

"""Local identities for explicit room names in PokerStars-format exports."""

from fpdb_3_legacy.offline_club_rooms import OFFLINE_CLUB_SITES, canonical_club_room

# These are FPDB site IDs, independent of the IDs in the source files.
EXPLICIT_STARS_SITES = {
    "MPLPoker": (166, "MP"),
    "SupremaPoker": (167, "SP"),
}
OFFLINE_STARS_SITES = {**OFFLINE_CLUB_SITES, **EXPLICIT_STARS_SITES}
_NAMES = {name.casefold(): name for name in EXPLICIT_STARS_SITES}


def canonical_stars_room(name):
    """Resolve an explicit room without assigning it to PokerStars."""
    return canonical_club_room(name) or _NAMES.get(name.casefold())

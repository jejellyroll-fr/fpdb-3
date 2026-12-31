"""Local site identities for explicit offline club exports."""

# These are FPDB IDs. External numeric site IDs are never used.
OFFLINE_CLUB_SITES = {
    "ClubGG": (156, "CG"),
    "PPPoker": (157, "PP"),
    "Pokerrr 2": (158, "P2"),
    "RedDragon": (159, "RD"),
    "PokerBros": (29, "PB"),
}

_CANONICAL = {name.casefold(): name for name in OFFLINE_CLUB_SITES}


def canonical_club_room(name):
    return _CANONICAL.get("pokerrr 2" if name.casefold() == "pokerrr2" else name.casefold())

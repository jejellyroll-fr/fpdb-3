"""Rule-specific reconstruction for the verified historical preview."""

from typing import Any

from fpdb_3_legacy.squeeze_rederivation import UnsupportedSqueezeEvidence, rederive_nlhe_squeeze
from fpdb_3_legacy.statistical_repair import RULES, Rule
from fpdb_3_legacy.verified_repair_preview import UnsupportedHistoricalRule


def reconstruct_historical_rule(hand: Any, rule: Rule) -> dict[str, dict[str, bool]]:
    """Reconstruct supported fields from the parsed source, without database access.

    Other rule families remain unsupported until their independent
    reconstructors are certified against saved rows and clean imports.
    """
    if rule != RULES["squeeze"]:
        raise UnsupportedHistoricalRule("unsupported_rule")
    try:
        flags = rederive_nlhe_squeeze(hand)
    except UnsupportedSqueezeEvidence as error:
        raise UnsupportedHistoricalRule(str(error)) from error
    return {
        player: {"street0_SqueezeChance": value.chance, "street0_SqueezeDone": value.done}
        for player, value in flags.items()
    }

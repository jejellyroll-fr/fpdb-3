"""Rule-specific reconstruction for the verified historical preview."""

from typing import Any

from fpdb_3_legacy.check_raise_rederivation import UnsupportedCheckRaiseEvidence, rederive_nlhe_check_raise_v2
from fpdb_3_legacy.direct_cbet_rederivation import UnsupportedCbetEvidence, rederive_nlhe_direct_cbets
from fpdb_3_legacy.opener_four_bet_rederivation import UnsupportedFourBetEvidence, rederive_nlhe_four_bets
from fpdb_3_legacy.squeeze_rederivation import UnsupportedSqueezeEvidence, rederive_nlhe_squeeze
from fpdb_3_legacy.statistical_repair import RULES, Rule
from fpdb_3_legacy.verified_repair_preview import UnsupportedHistoricalRule


def reconstruct_historical_rule(hand: Any, rule: Rule) -> dict[str, dict[str, bool | str | None]]:
    """Reconstruct supported fields from the parsed source, without database access.

    Other rule families remain unsupported until their independent
    reconstructors are certified against saved rows and clean imports.
    """
    try:
        if rule == RULES["check_raise_v2"]:
            return {player: dict(fields) for player, fields in rederive_nlhe_check_raise_v2(hand).items()}
        if rule == RULES["direct_cbet"]:
            flags = rederive_nlhe_direct_cbets(hand)
            result: dict[str, dict[str, bool | str | None]] = {player[1]: {} for player in hand.players}
            for (street, player), value in flags.items():
                letter = ("f", "t", "r")[street - 1]
                result[player].update({
                    f"foldToStreet{street}CBChance": value.chance,
                    f"foldToStreet{street}CBDone": value.folded,
                    f"enum_{letter}_cbet_action": value.response,
                })
            return result
        if rule == RULES["squeeze"]:
            squeeze_flags = rederive_nlhe_squeeze(hand)
            fields = ("street0_SqueezeChance", "street0_SqueezeDone")
            return {player: dict(zip(fields, (value.chance, value.done), strict=True))
                    for player, value in squeeze_flags.items()}
        elif rule == RULES["opener_four_bet"]:
            four_bet_flags = rederive_nlhe_four_bets(hand).opener
            fields = ("street0_4BChance", "street0_4BDone")
            return {player: dict(zip(fields, (value.chance, value.done), strict=True))
                    for player, value in four_bet_flags.items()}
        else:
            raise UnsupportedHistoricalRule("unsupported_rule")
    except (UnsupportedSqueezeEvidence, UnsupportedFourBetEvidence, UnsupportedCbetEvidence,
            UnsupportedCheckRaiseEvidence) as error:
        raise UnsupportedHistoricalRule(str(error)) from error

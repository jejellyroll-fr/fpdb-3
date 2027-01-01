"""Postflop stats: continuation bets, probes, check-raises, postflop 3-bets and 4-bets,
and the flop, turn and river stat families."""

# Copyright 2008-2011 Carl Gherardi
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, version 3 of the License.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.
# In the "official" distribution you can find the license in agpl-3.0.txt.

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from fpdb_3_legacy.cbet_responses import (
    continuation_aggressor,
    direct_cbet_responses,
    direct_cbet_situations,
)
from fpdb_3_legacy.derived_stats_base import (
    MIN_ACTIONS_FOR_CHECK_CALL_RAISE,
    DerivedStatsBase,
)
from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitDecision, fixed_limit_timeline
from fpdb_3_legacy.fixed_limit_profiles import resolve_fixed_limit_profile
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.raise_eligibility import (
    PotLimitPolicy,
    _decision_source_context,
    classify_raise_eligibility,
    hand_decision_timeline,
    resolve_pot_limit_policy,
)

log = get_logger("derived_stats")


def _draw_source_stacks(hand: Any, source_seats: Any, seats: Any) -> dict[str, Decimal] | None:
    inactive = set(getattr(hand, "_source_inactive_players", ()) or ())
    inactive.update(getattr(hand, "sitout", ()) or ())
    try:
        stacks: dict[str, Decimal] = {}
        for seat in seats:
            if not isinstance(seat, (list, tuple)) or len(seat) < (4 if source_seats else 3):
                return None
            if (source_seats and seat[3]) or seat[1] in inactive:
                continue
            player = str(seat[1])
            if not player or player in stacks:
                return None
            stacks[player] = Decimal(str(seat[2]).replace(",", ""))
    except (ArithmeticError, TypeError, ValueError):
        return None
    if not stacks or any(not stack.is_finite() or stack <= 0 for stack in stacks.values()):
        return None
    return stacks


def _valid_draw_source_actions(streets: Any, actions: Any, stacks: dict[str, Decimal]) -> bool:
    # A missing or unrecognized action can change the price or a player's
    # stack. Do not certify any rights from a partial replay.
    known = {
        "ante",
        "antes",
        "small blind",
        "secondsb",
        "big blind",
        "both",
        "bring-in",
        "bring in",
        "bringin",
        "straddle",
        "button blind",
        "dead blind",
        "discards",
        "stands pat",
        "checks",
        "check",
        "calls",
        "call",
        "bets",
        "bet",
        "raises",
        "raise",
        "completes",
        "complete",
        "folds",
        "fold",
        "cashout",
        "cash out",
        "uncalled",
        "uncalled bet",
        "rake",
        "collect",
    }
    for street in streets:
        street_actions = actions.get(street)
        if not isinstance(street_actions, (list, tuple)):
            return False
        for action in street_actions:
            if (
                not isinstance(action, (list, tuple))
                or len(action) < 2
                or str(action[0]) not in stacks
                or str(action[1]).strip().lower() not in known
            ):
                return False
            kind = str(action[1]).strip().lower()
            if kind in {
                "ante",
                "antes",
                "small blind",
                "secondsb",
                "big blind",
                "both",
                "bring-in",
                "bring in",
                "bringin",
                "straddle",
                "button blind",
                "dead blind",
                "calls",
                "call",
                "bets",
                "bet",
                "raises",
                "raise",
                "completes",
                "complete",
            }:
                try:
                    amount = Decimal(str(action[2]))
                except (ArithmeticError, IndexError, TypeError, ValueError):
                    return False
                if not amount.is_finite() or amount < 0:
                    return False
    return True


def _draw_fixed_limit_decisions(hand: Any) -> dict[tuple[str, int], FixedLimitDecision]:
    """Map proven draw profile decisions back to the original action indices.

    Draw events remain in the source numbering. An unverified profile or an
    incomplete trace leaves rights unknown, including for recorded raises.
    """
    game = getattr(hand, "gametype", None)
    if not isinstance(game, dict) or game.get("base") != "draw" or game.get("limitType") != "fl":
        return {}
    profile = resolve_fixed_limit_profile(hand)
    if profile is None:
        return {}
    streets = getattr(hand, "actionStreets", None)
    actions = getattr(hand, "actions", None)
    source_seats = getattr(hand, "_source_seats", None)
    seats = source_seats or getattr(hand, "players", None)
    if not isinstance(streets, (list, tuple)) or not isinstance(actions, dict) or not seats:
        return {}
    stacks = _draw_source_stacks(hand, source_seats, seats)
    if stacks is None or not _valid_draw_source_actions(streets, actions, stacks):
        return {}
    sizes = dict(profile.bet_sizes_by_street)
    rules = {index: rule for index in sizes if (rule := profile.rules_for_street(index)) is not None}
    timeline = fixed_limit_timeline(actions, streets, stacks, sizes, profile.max_full_bets, rules_by_street=rules)
    result: dict[tuple[str, int], FixedLimitDecision] = {}
    number = 0
    for street_index, street in enumerate(streets, -1):
        for action_index, _action in enumerate(actions.get(street, ())):
            number += 1
            decision = timeline.get((street_index, number))
            if decision is not None:
                result[(street, action_index)] = decision
    return result


def _postflop_minimum_raise(hand: Any) -> Decimal | None:
    gametype = getattr(hand, "gametype", None)
    if not isinstance(gametype, dict):
        return None
    try:
        big_blind = Decimal(str(gametype.get("bb")))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return big_blind if big_blind > 0 else None


def _postflop_can_raise(
    hand: Any,
    decision: Any,
    prior_actions: list,
    player: str,
    players: tuple,
    minimum_raise: Decimal | None,
) -> bool | None:
    """Keep unknown rights unknown when the hold'em/Omaha policy is unavailable."""
    if decision is not None:
        return decision.can_raise
    # Hand imports DerivedStats, so defer this import until calculation time.
    from fpdb_3_legacy.Hand import Hand

    gametype = getattr(hand, "gametype", {})
    if isinstance(hand, Hand) and (
        gametype.get("base") == "hold" or gametype.get("limitType") in {"fl", "pl"}
    ):
        return None
    # Legacy hand-like callers and other game families retain their existing
    # calculation until they provide a supported source timeline.
    if gametype.get("limitType") == "fl":
        return True
    return classify_raise_eligibility(
        prior_actions, player, players,
        initial_full_raise=minimum_raise, initial_live_price=Decimal(0),
    ).can_raise


def _source_situation_index(situations):
    """Do not resolve duplicate action numbers to an arbitrary decision."""
    indexed = {}
    duplicates = set()
    for situation in situations:
        if situation.action_no in indexed:
            duplicates.add(situation.action_no)
        indexed[situation.action_no] = situation
    return {number: value for number, value in indexed.items() if number not in duplicates}


def _postflop_situations(owner, hand):
    from fpdb_3_legacy.Hand import Hand

    situations = getattr(owner, "situations", None)
    if not situations and not isinstance(hand, Hand):
        return None  # Older hand-like callers have no source action rows.
    return _source_situation_index(situations or ())


def _bound_postflop_raise(hand, decision, prior_actions, player, players, minimum_raise, situations):
    """Require the legal decision and the situation to name the same live wager."""
    if decision is None and situations is not None:
        return None
    if decision is not None and situations is not None:
        source = decision.source_id
        situation = situations.get(source.source_action) if source is not None else None
        wager = situation.facing_wager if situation is not None else None
        context = _decision_source_context(hand)
        seats = context[3] if context is not None else {}
        if source is None or situation is None or wager is None:
            return None
        same_actor = (situation.player == player and decision.player == player and source.seat == seats.get(player))
        same_hand = (source.room == getattr(hand, "sitename", None)
                     and source.hand == str(getattr(hand, "handid", "")) and source.street == situation.street_name.lower())
        same_wager = (wager.player == situation.facing_player and decision.facing_seat == seats.get(wager.player)
                      and wager.action_no == decision.facing_source_action and wager.street == situation.street)
        if not (same_actor and same_hand and same_wager):
            return None
    return _postflop_can_raise(hand, decision, prior_actions, player, players, minimum_raise)


def _record_postflop_fold(stats, chance, done, action, situation, wager_number, bettor, player, legacy=False):
    """A fold responds to the specific 3-bet/4-bet, even without raise rights."""
    wager = situation.facing_wager if situation is not None else None
    known = legacy or (wager is not None and situation.player == player and wager.street == situation.street
                       and wager.action_no == wager_number and wager.player == bettor)
    stats[chance] = _stat_or(stats.get(chance, False), True if known else None)
    stats[done] = _stat_or(stats.get(done, False), action == "folds" if known else None)


def _street_action_offset(hand, street):
    index = hand.actionStreets.index(street)
    return sum(len(hand.actions.get(name, ())) for name in hand.actionStreets[:index])


def _stat_or(previous: bool | None, value: bool | None) -> bool | None:
    """Combine decisions at player/hand grain without treating unknown as false."""
    if previous is True or value is True:
        return True
    if previous is None or value is None:
        return None
    return False


def _record_postflop_raise(stats: dict, chance: str, done: str, eligible: bool | None, aggressive: bool) -> None:
    stats[chance] = _stat_or(stats.get(chance, False), eligible)
    event = None if eligible is None else eligible and aggressive
    stats[done] = _stat_or(stats.get(done, False), event)


class DerivedStatsPostflopMixin(DerivedStatsBase):
    """Calculate the postflop stats."""

    def calcCBets(self, hand: Any) -> None:  # noqa: C901, PLR0912
        """Calculate continuation bets for all players."""
        if not hasattr(self, "handsplayers"):
            return

        # A c-bet carries the last aggressor's initiative from the previous
        # street. In particular, a PFR who checks the flop and leads the turn
        # has a delayed turn c-bet, not a turn barrel.
        preflop_aggressor = self.lastBetOrRaiser(hand.actions, hand.actionStreets[1])
        if preflop_aggressor in self.handsplayers:
            for i in range(1, min(5, len(hand.actionStreets) - 1)):
                stats = self.handsplayers[preflop_aggressor]
                stats.setdefault(f"street{i}CBChance", False)
                stats.setdefault(f"street{i}CBDone", False)

        aggressor = preflop_aggressor
        for i in range(1, min(5, len(hand.actionStreets) - 1)):
            street_name = hand.actionStreets[i + 1]
            street_actions = hand.actions.get(street_name, [])

            if aggressor and aggressor in self.handsplayers:
                player_stats = self.handsplayers[aggressor]
                chance_key = f"street{i}CBChance"
                done_key = f"street{i}CBDone"
                player_stats.setdefault(chance_key, False)
                player_stats.setdefault(done_key, False)

                acted_on_street = any(act[0] == aggressor for act in street_actions)
                if acted_on_street and self.noBetsBefore(hand.actions, street_name, aggressor):
                    player_stats[chance_key] = True
                    for act in street_actions:
                        if act[0] == aggressor and act[1] not in ("discards", "stands pat"):
                            cbet_made = act[1] in ("bets", "raises", "completes")
                            if cbet_made:
                                player_stats[done_key] = True
                                cbet_position = street_actions.index(act)
                                if getattr(self, "situations", None):
                                    responses = ((s.player, s.response == "fold") for s in
                                                 direct_cbet_situations(self.situations, i, aggressor))
                                else:
                                    responses = ((r[0], r[1] == "folds") for r in
                                                 direct_cbet_responses(street_actions, cbet_position))
                                for player, folded in responses:
                                    opponent_stats = self.handsplayers.get(player)
                                    if opponent_stats is not None:
                                        opponent_stats[f"foldToStreet{i}CBChance"] = True
                                        if folded:
                                            opponent_stats[f"foldToStreet{i}CBDone"] = True
                            break
            aggressor = continuation_aggressor(street_actions, aggressor)

        if preflop_aggressor:
            self._calc_delayed_turn_cbet(hand, preflop_aggressor)
            self._calc_turn_probe(hand, preflop_aggressor)

    def _calc_turn_probe(self, hand: Any, preflop_aggressor: str) -> None:
        """Turn probe bet: a non-PFR opens the turn after the PFR checked the flop.

        The mirror of a delayed c-bet. Precondition: the PFR had a flop c-bet
        chance but checked (declined) it. Then the first non-PFR player to act on
        the turn with no bet in front of them gets a probe *chance*; if that
        action is a bet/raise it is a probe *done*. Only that first eligible
        player is credited (once a bet lands, others are facing it, not probing).
        """
        pfr = self.handsplayers.get(preflop_aggressor)
        if pfr is None or len(hand.actionStreets) < 4:
            return
        # PFR must have had a flop c-bet chance and checked it (declined the lead,
        # not faced+called a bet — same "checked flop" test as the delayed c-bet).
        if not pfr.get("street1CBChance") or pfr.get("street1CBDone"):
            return
        flop_actions = hand.actions.get(hand.actionStreets[2], [])
        pfr_flop = [a[1] for a in flop_actions if a[0] == preflop_aggressor]
        if "checks" not in pfr_flop or any(act in ("bets", "raises", "calls", "folds") for act in pfr_flop):
            return

        turn_actions = hand.actions.get(hand.actionStreets[3], [])
        bet_before = False
        for player, kind, *_ in turn_actions:
            if player == preflop_aggressor:
                if kind in ("bets", "raises"):
                    return  # PFR led the turn (delayed c-bet), not a probe spot
                continue  # PFR checked behind/ahead — keep scanning for a prober
            if bet_before:
                return  # this player is facing a bet, not opening
            hp = self.handsplayers.get(player)
            if hp is not None:
                hp.setdefault("street2ProbeChance", False)
                hp.setdefault("street2ProbeDone", False)
                hp["street2ProbeChance"] = True
                if kind in ("bets", "raises"):
                    hp["street2ProbeDone"] = True
            return  # only the first eligible non-PFR is credited

    def _calc_delayed_turn_cbet(self, hand: Any, preflop_aggressor: str) -> None:
        """Delayed turn c-bet: PFR checks the flop, then opens the turn.

        Chance: the preflop aggressor had a flop c-bet chance, *checked* the flop
        (declined the lead and did not face+call a bet), reaches the turn, and is
        able to open it (no bet has occurred when they act). Done: they bet or
        raise the turn in that spot. Uses HandsPlayers.position encoding-free
        action data, so it is correct in and out of position.
        """
        hp = self.handsplayers.get(preflop_aggressor)
        if hp is None:
            return
        hp.setdefault("street2DelayedCBChance", False)
        hp.setdefault("street2DelayedCBDone", False)

        # Need a flop (street index 2) and a turn (street index 3).
        if len(hand.actionStreets) < 4:
            return

        # The PFR must have had a flop c-bet chance but declined it.
        if not hp.get("street1CBChance") or hp.get("street1CBDone"):
            return

        # Genuine "checked flop": the PFR checked and did NOT bet/raise/call/fold
        # the flop (a check-call faces a bet, so it is not a delayed-cbet setup).
        flop_actions = hand.actions.get(hand.actionStreets[2], [])
        pfr_flop = [a[1] for a in flop_actions if a[0] == preflop_aggressor]
        if "checks" not in pfr_flop or any(act in ("bets", "raises", "calls", "folds") for act in pfr_flop):
            return

        # On the turn, the PFR may open only if no bet has occurred when they act.
        turn_actions = hand.actions.get(hand.actionStreets[3], [])
        bet_before_pfr = False
        for act in turn_actions:
            if act[0] == preflop_aggressor:
                if not bet_before_pfr:
                    hp["street2DelayedCBChance"] = True
                    if act[1] in ("bets", "raises"):
                        hp["street2DelayedCBDone"] = True
                return
            if act[1] in ("bets", "raises"):
                bet_before_pfr = True

    def calcCheckCallRaise(self, hand: Any, *, pot_limit_policy: PotLimitPolicy | None = None,  # pylint: disable=invalid-name
                            reopening_policy: str | None = None) -> None:
        """Calculate check-call and check-raise statistics."""
        if not hasattr(self, "handsplayers"):
            return

        if pot_limit_policy is None and reopening_policy is None:
            decision_timeline = hand_decision_timeline(hand)
        else:
            decision_timeline = hand_decision_timeline(
                hand, pot_limit_policy=pot_limit_policy, reopening_policy=reopening_policy
            )
        decisions = decision_timeline.decisions
        draw_decisions = _draw_fixed_limit_decisions(hand)
        gametype = getattr(hand, "gametype", None)
        is_draw = isinstance(gametype, dict) and gametype.get("base") == "draw"

        for i in range(1, min(5, len(hand.actionStreets) - 1)):
            street_name = hand.actionStreets[i + 1]
            street_actions = hand.actions.get(street_name, [])
            if is_draw and (
                street_name not in hand.actions
                or not isinstance(street_actions, (list, tuple))
                or any(not isinstance(action, (list, tuple)) or len(action) < 2 for action in street_actions)
            ):
                for player in self.handsplayers:
                    self.handsplayers[player][f"street{i}CheckRaiseChanceV2"] = None
                    self.handsplayers[player][f"street{i}CheckRaiseDoneV2"] = None
                continue

            for player in self.handsplayers:
                # Draw actions share the street action list with betting
                # actions.  They are not betting decisions: in draw games a
                # discard or stand-pat may precede the player's first check.
                # Keep the original ordered list for response attribution,
                # while finding the first betting action independently.
                player_actions = [act for act in street_actions if act[0] == player]
                betting_actions = [act for act in player_actions if act[1] not in ("discards", "stands pat")]

                if len(betting_actions) >= MIN_ACTIONS_FOR_CHECK_CALL_RAISE:
                    first_action = betting_actions[0]
                    if first_action[1] == "checks":
                        # Initialize street stats if they don't exist (for run-it-twice scenarios)
                        if f"street{i}CheckCallRaiseChance" not in self.handsplayers[player]:
                            self.handsplayers[player][f"street{i}CheckCallRaiseChance"] = False
                        if f"street{i}CheckCallDone" not in self.handsplayers[player]:
                            self.handsplayers[player][f"street{i}CheckCallDone"] = False
                        if f"street{i}CheckRaiseDone" not in self.handsplayers[player]:
                            self.handsplayers[player][f"street{i}CheckRaiseDone"] = False

                        self.handsplayers[player][f"street{i}CheckCallRaiseChance"] = True

                        # Look for subsequent action
                        for subsequent_action in betting_actions[1:]:
                            if subsequent_action[1] == "calls":
                                self.handsplayers[player][f"street{i}CheckCallDone"] = True
                                break
                            if subsequent_action[1] == "raises":
                                self.handsplayers[player][f"street{i}CheckRaiseDone"] = True
                                break

                # V2 counts only a check followed by a wager and a legal raise
                # decision. The observed response cannot prove that right.
                # Calls, folds and raises all require pre-action evidence.
                chance_key = f"street{i}CheckRaiseChanceV2"
                done_key = f"street{i}CheckRaiseDoneV2"
                self.handsplayers[player].setdefault(chance_key, False)
                self.handsplayers[player].setdefault(done_key, False)
                if not betting_actions or betting_actions[0][1] != "checks":
                    continue

                first_check_index = next(
                    index
                    for index, action in enumerate(street_actions)
                    if action[0] == player and action[1] == "checks"
                )
                wager_seen = False
                intervening_raise = False
                for action_index in range(first_check_index + 1, len(street_actions)):
                    action = street_actions[action_index]
                    action_player, action_type = action[0], action[1]
                    if action_player == player:
                        if not wager_seen or action_type not in ("calls", "folds", "raises"):
                            continue
                        # A raise over the opening wager changes the decision
                        # to a response to a raise. It is not a check-raise
                        # opportunity, even if the player can legally re-raise.
                        decision: Any = decisions.get((street_name, action_index)) if decisions else None
                        draw_decision = draw_decisions.get((street_name, action_index))
                        if draw_decision is not None:
                            # The observed response must actually face a wager.
                            decision = draw_decision if draw_decision.to_call > 0 else None
                        if intervening_raise:
                            # The action sequence identifies a response to a
                            # raise, even when legal raise rights are unavailable.
                            break
                        if decision is None or decision.can_raise is None:
                            # Eligibility is unknown for this response. Keep it
                            # NULL so an observed raise cannot selectively prove
                            # its own denominator, and calls/folds do not become
                            # measured non-opportunities.
                            self.handsplayers[player][chance_key] = None
                            self.handsplayers[player][done_key] = None
                        elif decision.can_raise:
                            self.handsplayers[player][chance_key] = True
                            self.handsplayers[player][done_key] = action_type == "raises"
                        elif action_type == "raises":
                            # Contradictory action history and legal state is not
                            # a certifiable opportunity either.
                            self.handsplayers[player][chance_key] = None
                            self.handsplayers[player][done_key] = None
                        break
                    if action_type in ("bets", "raises", "completes"):
                        intervening_raise = wager_seen and action_type == "raises"
                        wager_seen = True

    def calc3BetPostflop(self, hand: Any, *, pot_limit_policy: PotLimitPolicy | None = None) -> None:  # pylint: disable=invalid-name
        """Per-street postflop 3-bet (re-raise) chance/done and fold-to-3bet.

        A postflop 3-bet is the third level of aggression on a street
        (bet -> raise -> re-raise), mirroring PT4's ``flg_f/t/r_3bet``. For each
        postflop street (flop, turn, river) ``bet_level`` counts aggressive
        actions; a player faces a 3-bet opportunity when it is their turn with
        ``bet_level == 2`` (a bet and a raise have already happened) and
        completes it by raising. The level-2 raiser then faces fold-to-3bet once
        a re-raise lands.

        Results are written to the ``street{1,2,3}_3BChance/3BDone`` and
        ``FoldTo3BChance/Done`` player keys.
        """
        if not getattr(self, "handsplayers", None):
            return
        # actionStreets: [BLINDSANTES, PREFLOP, FLOP, TURN, RIVER] for hold'em.
        pot_limit_policy = pot_limit_policy or resolve_pot_limit_policy(hand)
        decision_timeline = (hand_decision_timeline(hand, pot_limit_policy=pot_limit_policy)
                             if pot_limit_policy is not None else hand_decision_timeline(hand))
        minimum_raise = _postflop_minimum_raise(hand)
        source_situations = _postflop_situations(self, hand)
        for idx, street in enumerate(hand.actionStreets[2:], start=1):
            bet_level = 0
            raiser = None  # player who pushed bet_level to 2 (the "raise")
            live_wager_no = None
            live_wager_player = None
            offset = _street_action_offset(hand, street)
            street_actions = hand.actions.get(street, [])
            street_players = tuple({str(action[0]) for action in street_actions if len(action) >= 2})
            for action_index, action in enumerate(street_actions):
                pname, act = action[0], action[1]
                ps = self.handsplayers.get(pname)
                if ps is None:
                    continue
                aggr = act in ("bets", "raises", "completes")
                # Facing a raise after a bet: this player can re-raise (3-bet).
                if bet_level == 2 and pname != raiser:
                    decisions = decision_timeline.decisions
                    decision = decisions.get((street, action_index)) if decisions else None
                    can_raise = _bound_postflop_raise(
                        hand, decision, street_actions[:action_index], pname, street_players, minimum_raise,
                        source_situations,
                    )
                    if decision is not None:
                        log.debug("Postflop 3-bet raise eligibility for %s: %s (%s)", pname, can_raise, decision.reason)
                    else:
                        log.debug(
                            "Postflop 3-bet uses legacy eligibility path: %s",
                            decision_timeline.unsupported_reason,
                        )
                    _record_postflop_raise(ps, f"street{idx}_3BChance", f"street{idx}_3BDone", can_raise, aggr)
                # Attribute only the response to the live 3-bet. A later fold
                # can face a 4-bet or higher after this player already called.
                if bet_level == 3 and pname == raiser:
                    _record_postflop_fold(ps, f"street{idx}_FoldTo3BChance", f"street{idx}_FoldTo3BDone", act,
                                          source_situations.get(offset + action_index + 1)
                                          if source_situations is not None else None, live_wager_no, live_wager_player, pname,
                                          legacy=source_situations is None)
                if aggr:
                    bet_level += 1
                    live_wager_no = offset + action_index + 1
                    live_wager_player = pname
                    if bet_level == 2:
                        raiser = pname

    def calc4BetPostflop(self, hand: Any, *, pot_limit_policy: PotLimitPolicy | None = None) -> None:  # pylint: disable=invalid-name
        """Per-street postflop 4-bet chance/done and fold-to-4bet.

        A postflop 4-bet is the fourth level of aggression on a street
        (bet -> raise -> re-raise -> re-re-raise), mirroring PT4's
        ``flg_f/t/r_4bet`` family. The player who made the 3-bet then faces
        fold-to-4bet once a 4-bet lands.
        """
        if not getattr(self, "handsplayers", None):
            return

        pot_limit_policy = pot_limit_policy or resolve_pot_limit_policy(hand)
        decision_timeline = (hand_decision_timeline(hand, pot_limit_policy=pot_limit_policy)
                             if pot_limit_policy is not None else hand_decision_timeline(hand))
        minimum_raise = _postflop_minimum_raise(hand)
        source_situations = _postflop_situations(self, hand)
        for idx, street in enumerate(hand.actionStreets[2:], start=1):
            bet_level = 0
            three_bettor = None
            live_wager_no = None
            live_wager_player = None
            offset = _street_action_offset(hand, street)
            street_actions = hand.actions.get(street, [])
            street_players = tuple({str(action[0]) for action in street_actions if len(action) >= 2})
            for action_index, action in enumerate(street_actions):
                pname, act = action[0], action[1]
                ps = self.handsplayers.get(pname)
                if ps is None:
                    continue

                aggr = act in ("bets", "raises", "completes")
                if bet_level == 3 and pname != three_bettor:
                    decisions = decision_timeline.decisions
                    decision = decisions.get((street, action_index)) if decisions else None
                    can_raise = _bound_postflop_raise(
                        hand, decision, street_actions[:action_index], pname, street_players, minimum_raise,
                        source_situations,
                    )
                    if decision is not None:
                        log.debug("Postflop 4-bet raise eligibility for %s: %s (%s)", pname, can_raise, decision.reason)
                    else:
                        log.debug(
                            "Postflop 4-bet uses legacy eligibility path: %s",
                            decision_timeline.unsupported_reason,
                        )
                    _record_postflop_raise(ps, f"street{idx}_4BChance", f"street{idx}_4BDone", can_raise, aggr)
                # A subsequent fold after responding to the 4-bet faces a
                # different wager and must not be counted as a fold to 4-bet.
                if bet_level == 4 and pname == three_bettor:
                    _record_postflop_fold(ps, f"street{idx}_FoldTo4BChance", f"street{idx}_FoldTo4BDone", act,
                                          source_situations.get(offset + action_index + 1)
                                          if source_situations is not None else None, live_wager_no, live_wager_player, pname,
                                          legacy=source_situations is None)
                if aggr:
                    bet_level += 1
                    live_wager_no = offset + action_index + 1
                    live_wager_player = pname
                    if bet_level == 3:
                        three_bettor = pname

    def calcPostflopOpen(self, hand: Any) -> None:
        """Track who had a chance to make, and who made, the first postflop bet.

        PT4's flop/turn/river open flags represent the first voluntary bet into
        an unopened postflop street. Players who act before the first bet have an
        opportunity; the player who makes that first bet also records done.
        """
        if not getattr(self, "handsplayers", None):
            return

        for idx, street in enumerate(hand.actionStreets[2:], start=1):
            opened = False
            for action in hand.actions.get(street, []):
                pname, act = action[0], action[1]
                ps = self.handsplayers.get(pname)
                if ps is None or opened:
                    continue

                ps[f"street{idx}OpenChance"] = True
                if act in ("bets", "completes"):
                    ps[f"street{idx}OpenDone"] = True
                    opened = True

    def calcPostflopFirstRaise(self, hand: Any) -> None:
        """Mark the first player to raise on each postflop street."""
        if not getattr(self, "handsplayers", None):
            return

        for idx, street in enumerate(hand.actionStreets[2:], start=1):
            for action in hand.actions.get(street, []):
                pname, act = action[0], action[1]
                if act == "raises" and pname in self.handsplayers:
                    self.handsplayers[pname][f"street{idx}FirstRaise"] = True
                    break

    def calcFaceRaise(self, hand: Any) -> None:
        """Mark players who act while facing a raise on each street."""
        if not getattr(self, "handsplayers", None):
            return

        for idx, street in enumerate(hand.actionStreets[1:], start=0):
            raise_seen = False
            for action in hand.actions.get(street, []):
                pname, act = action[0], action[1]
                ps = self.handsplayers.get(pname)
                if (
                    ps is not None
                    and raise_seen
                    and act
                    not in (
                        "small blind",
                        "big blind",
                        "secondsb",
                        "both",
                        "button blind",
                        "ante",
                        "bringin",
                    )
                ):
                    ps[f"street{idx}FaceRaise"] = True
                if act in ("raises", "completes"):
                    raise_seen = True

    def calcFlopStats(self, hand: Any) -> None:
        """Calculate flop-specific statistics."""
        log.debug("Starting calcFlopStats for hand ID: %s", hand.handid)
        if not hasattr(self, "handsplayers"):
            log.debug("calcFlopStats: handsplayers not available, returning")
            return

        # Get flop actions (street2 in actionStreets, since 0=blinds, 1=preflop, 2=flop)
        if len(hand.actionStreets) < 3:
            log.debug("calcFlopStats: No flop street available (actionStreets length: %s)", len(hand.actionStreets))
            return  # No flop

        flop_actions = hand.actions.get(hand.actionStreets[2], [])
        log.debug("calcFlopStats: Flop actions extracted: %s", flop_actions)
        if not flop_actions:
            log.debug("calcFlopStats: No flop actions found")
            return

        # Find preflop aggressor (last raiser/bettor from preflop)
        preflop_actions = hand.actions.get(hand.actionStreets[1], [])
        log.debug("calcFlopStats: Preflop actions: %s", preflop_actions)
        preflop_aggressor = None
        for act in reversed(preflop_actions):
            if act[1] in ["raises", "bets"]:
                preflop_aggressor = act[0]
                break
        log.debug("calcFlopStats: Preflop aggressor: %s", preflop_aggressor)

        # If no preflop aggressor, skip donk calculations
        if not preflop_aggressor:
            log.debug("calcFlopStats: No preflop aggressor found, skipping donk calculations")
            return

        # Get players who saw the flop
        flop_players = [act[0] for act in flop_actions]
        flop_players = list(dict.fromkeys(flop_players))  # Remove duplicates while preserving order
        log.debug("calcFlopStats: Flop players: %s", flop_players)

        # Find position of preflop aggressor in flop action order
        aggressor_position = -1
        if preflop_aggressor in flop_players:
            aggressor_position = flop_players.index(preflop_aggressor)
        log.debug("calcFlopStats: Aggressor position: %s", aggressor_position)

        # Players who act before the aggressor are out of position
        oop_players = flop_players[:aggressor_position] if aggressor_position >= 0 else []
        log.debug("calcFlopStats: OOP players: %s", oop_players)

        # Set donk opportunity for OOP players who saw the flop
        log.debug("calcFlopStats: Setting donk opportunities for OOP players")
        for player in oop_players:
            if player in self.handsplayers and self.handsplayers[player].get("street1Seen", False):
                log.debug("calcFlopStats: Setting flg_f_donk_opp=True for player %s", player)
                self.handsplayers[player]["flg_f_donk_opp"] = True
            else:
                log.debug(
                    "calcFlopStats: Skipping donk opportunity for player %s (not in handsplayers or didn't see flop)",
                    player,
                )

        # Find first bet on flop (donk bet)
        first_bet_player = None
        for act in flop_actions:
            if act[1] in ["bets", "raises"]:
                first_bet_player = act[0]
                break
        log.debug("calcFlopStats: First bet player: %s", first_bet_player)

        # If the first bet was by an OOP player, mark as donk
        if first_bet_player and first_bet_player in oop_players:
            log.debug(
                "calcFlopStats: Setting flg_f_donk=True for player %s (first bet by OOP player)", first_bet_player
            )
            self.handsplayers[first_bet_player]["flg_f_donk"] = True
            if (
                preflop_aggressor
                and preflop_aggressor in self.handsplayers
                and self.handsplayers[preflop_aggressor].get("street1Seen", False)
            ):
                log.debug(
                    "calcFlopStats: Setting flg_f_donk_def_opp=True for previous aggressor %s",
                    preflop_aggressor,
                )
                self.handsplayers[preflop_aggressor]["flg_f_donk_def_opp"] = True
        else:
            log.debug(
                "calcFlopStats: No donk bet detected (first_bet_player=%s, oop_players=%s)",
                first_bet_player,
                oop_players,
            )

        # Set fold and other flags
        log.debug("calcFlopStats: Setting fold and other flags")
        for act in flop_actions:
            player_name = act[0]
            action_type = act[1]

            if player_name not in self.handsplayers:
                log.debug("calcFlopStats: Player %s not in handsplayers, skipping", player_name)
                continue

            if action_type == "folds":
                log.debug("calcFlopStats: Setting flg_f_fold=True for player %s", player_name)
                self.handsplayers[player_name]["flg_f_fold"] = True

        # Set position and first to act flags
        log.debug("calcFlopStats: Setting position and first to act flags")
        for player in hand.players:
            player_name = player[1]
            has_position = self.handsplayers[player_name].get("street1InPosition", False)
            first_to_act = self.handsplayers[player_name].get("street1FirstToAct", False)
            log.debug(
                "calcFlopStats: Player %s - flg_f_has_position=%s, flg_f_first=%s",
                player_name,
                has_position,
                first_to_act,
            )
            self.handsplayers[player_name]["flg_f_has_position"] = has_position
            self.handsplayers[player_name]["flg_f_first"] = first_to_act

        log.debug("calcFlopStats: Completed calcFlopStats for hand ID: %s", hand.handid)

    def calcTurnStats(self, hand: Any) -> None:
        """Calculate turn-specific statistics."""
        log.debug("Starting calcTurnStats for hand ID: %s", hand.handid)
        if not hasattr(self, "handsplayers"):
            log.debug("calcTurnStats: handsplayers not available, returning")
            return

        # Get turn actions (street3 in actionStreets, since 0=blinds, 1=preflop, 2=flop, 3=turn)
        if len(hand.actionStreets) < 4:
            log.debug("calcTurnStats: No turn street available (actionStreets length: %s)", len(hand.actionStreets))
            return  # No turn

        # Validate that actionStreets[3] corresponds to turn street
        if hand.actionStreets[3] != "TURN":
            log.debug("calcTurnStats: Street 3 is not TURN, it's %s, returning", hand.actionStreets[3])
            return  # Not actually turn actions

        turn_actions = hand.actions.get(hand.actionStreets[3], [])
        log.debug("calcTurnStats: Turn actions extracted: %s", turn_actions)
        if not turn_actions:
            log.debug("calcTurnStats: No turn actions found")
            return

        # Find preflop aggressor (last raiser/bettor from preflop)
        preflop_actions = hand.actions.get(hand.actionStreets[1], [])
        log.debug("calcTurnStats: Preflop actions: %s", preflop_actions)
        preflop_aggressor = None
        for act in reversed(preflop_actions):
            if act[1] in ["raises", "bets"]:
                preflop_aggressor = act[0]
                break
        log.debug("calcTurnStats: Preflop aggressor: %s", preflop_aggressor)

        # Get players who saw the turn
        turn_players = [act[0] for act in turn_actions]
        turn_players = list(dict.fromkeys(turn_players))  # Remove duplicates while preserving order
        log.debug("calcTurnStats: Turn players: %s", turn_players)

        # For float and donk calculations, we need to consider the previous street's aggressor
        # For turn, the aggressor from flop
        flop_actions = hand.actions.get(hand.actionStreets[2], [])
        log.debug("calcTurnStats: Flop actions: %s", flop_actions)
        previous_aggressor = None
        for act in reversed(flop_actions):
            if act[1] in ["raises", "bets"]:
                previous_aggressor = act[0]
                break
        log.debug("calcTurnStats: Previous aggressor (from flop): %s", previous_aggressor)

        # If no previous aggressor, use preflop aggressor as fallback
        if not previous_aggressor:
            previous_aggressor = preflop_aggressor
            log.debug("calcTurnStats: Using preflop aggressor as fallback: %s", previous_aggressor)

        # Find position of previous aggressor in turn action order
        aggressor_position = -1
        if previous_aggressor and previous_aggressor in turn_players:
            aggressor_position = turn_players.index(previous_aggressor)
        log.debug("calcTurnStats: Aggressor position: %s", aggressor_position)

        # Players who act before the aggressor are out of position
        oop_players = turn_players[:aggressor_position] if aggressor_position >= 0 else []
        log.debug("calcTurnStats: OOP players: %s", oop_players)

        # Set donk opportunity for OOP players who saw the turn
        log.debug("calcTurnStats: Setting donk opportunities for OOP players")
        for player in oop_players:
            if player in self.handsplayers and self.handsplayers[player].get("street2Seen", False):
                log.debug("calcTurnStats: Setting flg_t_donk_opp=True for player %s", player)
                self.handsplayers[player]["flg_t_donk_opp"] = True
            else:
                log.debug(
                    "calcTurnStats: Skipping donk opportunity for player %s (not in handsplayers or didn't see turn)",
                    player,
                )

        # Find first bet on turn (donk bet)
        first_bet_player = None
        for act in turn_actions:
            if act[1] in ["bets", "raises"]:
                first_bet_player = act[0]
                break
        log.debug("calcTurnStats: First bet player: %s", first_bet_player)

        # If the first bet was by an OOP player, mark as donk
        if first_bet_player and first_bet_player in oop_players:
            log.debug(
                "calcTurnStats: Setting flg_t_donk=True for player %s (first bet by OOP player)", first_bet_player
            )
            self.handsplayers[first_bet_player]["flg_t_donk"] = True
            if (
                previous_aggressor
                and previous_aggressor in self.handsplayers
                and self.handsplayers[previous_aggressor].get("street2Seen", False)
            ):
                log.debug(
                    "calcTurnStats: Setting flg_t_donk_def_opp=True for previous aggressor %s",
                    previous_aggressor,
                )
                self.handsplayers[previous_aggressor]["flg_t_donk_def_opp"] = True
        else:
            log.debug(
                "calcTurnStats: No donk bet detected (first_bet_player=%s, oop_players=%s)",
                first_bet_player,
                oop_players,
            )

        self._set_float_stats(
            turn_actions,
            flop_actions,
            previous_aggressor,
            "street2Seen",
            "flg_t_float_opp",
            "flg_t_float",
            "flg_t_float_def_opp",
            "calcTurnStats",
        )

        # Set fold and other flags
        log.debug("calcTurnStats: Setting fold and other flags")
        for act in turn_actions:
            player_name = act[0]
            action_type = act[1]

            if player_name not in self.handsplayers:
                log.debug("calcTurnStats: Player %s not in handsplayers, skipping", player_name)
                continue

            if action_type == "folds":
                log.debug("calcTurnStats: Setting flg_t_fold=True for player %s", player_name)
                self.handsplayers[player_name]["flg_t_fold"] = True

        # Set position and first to act flags
        log.debug("calcTurnStats: Setting position and first to act flags")
        for player in hand.players:
            player_name = player[1]
            has_position = self.handsplayers[player_name].get("street3InPosition", False)
            first_to_act = self.handsplayers[player_name].get("street3FirstToAct", False)
            log.debug(
                "calcTurnStats: Player %s - flg_t_has_position=%s, flg_t_first=%s",
                player_name,
                has_position,
                first_to_act,
            )
            self.handsplayers[player_name]["flg_t_has_position"] = has_position
            self.handsplayers[player_name]["flg_t_first"] = first_to_act

        log.debug("calcTurnStats: Completed calcTurnStats for hand ID: %s", hand.handid)

    def calcRiverStats(self, hand: Any) -> None:
        """Calculate river-specific statistics."""
        log.debug("Starting calcRiverStats for hand ID: %s", hand.handid)
        if not hasattr(self, "handsplayers"):
            log.debug("calcRiverStats: handsplayers not available, returning")
            return

        # Get river actions (street4 in actionStreets, since 0=blinds, 1=preflop, 2=flop, 3=turn, 4=river)
        if len(hand.actionStreets) < 5:
            log.debug("calcRiverStats: No river street available (actionStreets length: %s)", len(hand.actionStreets))
            return  # No river

        river_actions = hand.actions.get(hand.actionStreets[4], [])
        log.debug("calcRiverStats: River actions extracted: %s", river_actions)
        if not river_actions:
            log.debug("calcRiverStats: No river actions found")
            return

        # Find previous aggressor from turn
        turn_actions = hand.actions.get(hand.actionStreets[3], [])
        log.debug("calcRiverStats: Turn actions: %s", turn_actions)
        previous_aggressor = None
        for act in reversed(turn_actions):
            if act[1] in ["raises", "bets"]:
                previous_aggressor = act[0]
                break
        log.debug("calcRiverStats: Previous aggressor (from turn): %s", previous_aggressor)

        # If no turn aggressor, use flop aggressor as fallback
        if not previous_aggressor:
            flop_actions = hand.actions.get(hand.actionStreets[2], [])
            log.debug("calcRiverStats: Flop actions: %s", flop_actions)
            for act in reversed(flop_actions):
                if act[1] in ["raises", "bets"]:
                    previous_aggressor = act[0]
                    break
            log.debug("calcRiverStats: Using flop aggressor as fallback: %s", previous_aggressor)

        # If still no aggressor, use preflop aggressor as fallback
        if not previous_aggressor:
            preflop_actions = hand.actions.get(hand.actionStreets[1], [])
            log.debug("calcRiverStats: Preflop actions: %s", preflop_actions)
            for act in reversed(preflop_actions):
                if act[1] in ["raises", "bets"]:
                    previous_aggressor = act[0]
                    break
            log.debug("calcRiverStats: Using preflop aggressor as fallback: %s", previous_aggressor)

        # Get players who saw the river
        river_players = [act[0] for act in river_actions]
        river_players = list(dict.fromkeys(river_players))  # Remove duplicates while preserving order
        log.debug("calcRiverStats: River players: %s", river_players)

        # Find position of previous aggressor in river action order
        aggressor_position = -1
        if previous_aggressor and previous_aggressor in river_players:
            aggressor_position = river_players.index(previous_aggressor)
        log.debug("calcRiverStats: Aggressor position: %s", aggressor_position)

        # Players who act before the aggressor are out of position
        oop_players = river_players[:aggressor_position] if aggressor_position >= 0 else []
        log.debug("calcRiverStats: OOP players: %s", oop_players)

        # Set donk opportunity for OOP players who saw the river
        log.debug("calcRiverStats: Setting donk opportunities for OOP players")
        for player in oop_players:
            if player in self.handsplayers and self.handsplayers[player].get("street3Seen", False):
                log.debug("calcRiverStats: Setting flg_r_donk_opp=True for player %s", player)
                self.handsplayers[player]["flg_r_donk_opp"] = True
            else:
                log.debug(
                    "calcRiverStats: Skipping donk opportunity for player %s (not in handsplayers or didn't see river)",
                    player,
                )

        # Find first bet on river (donk bet)
        first_bet_player = None
        for act in river_actions:
            if act[1] in ["bets", "raises"]:
                first_bet_player = act[0]
                break
        log.debug("calcRiverStats: First bet player: %s", first_bet_player)

        # If the first bet was by an OOP player, mark as donk
        if first_bet_player and first_bet_player in oop_players:
            log.debug(
                "calcRiverStats: Setting flg_r_donk=True for player %s (first bet by OOP player)", first_bet_player
            )
            self.handsplayers[first_bet_player]["flg_r_donk"] = True
            if (
                previous_aggressor
                and previous_aggressor in self.handsplayers
                and self.handsplayers[previous_aggressor].get("street3Seen", False)
            ):
                log.debug(
                    "calcRiverStats: Setting flg_r_donk_def_opp=True for previous aggressor %s",
                    previous_aggressor,
                )
                self.handsplayers[previous_aggressor]["flg_r_donk_def_opp"] = True
        else:
            log.debug(
                "calcRiverStats: No donk bet detected (first_bet_player=%s, oop_players=%s)",
                first_bet_player,
                oop_players,
            )

        previous_float_actions = turn_actions if turn_actions else hand.actions.get(hand.actionStreets[2], [])
        self._set_float_stats(
            river_actions,
            previous_float_actions,
            previous_aggressor,
            "street3Seen",
            "flg_r_float_opp",
            "flg_r_float",
            "flg_r_float_def_opp",
            "calcRiverStats",
        )

        # Set fold and other flags
        log.debug("calcRiverStats: Setting fold and other flags")
        for act in river_actions:
            player_name = act[0]
            action_type = act[1]

            if player_name not in self.handsplayers:
                log.debug("calcRiverStats: Player %s not in handsplayers, skipping", player_name)
                continue

            if action_type == "folds":
                log.debug("calcRiverStats: Setting flg_r_fold=True for player %s", player_name)
                self.handsplayers[player_name]["flg_r_fold"] = True

        # Set position and first to act flags
        log.debug("calcRiverStats: Setting position and first to act flags")
        for player in hand.players:
            player_name = player[1]
            has_position = self.handsplayers[player_name].get("street4InPosition", False)
            first_to_act = self.handsplayers[player_name].get("street4FirstToAct", False)
            log.debug(
                "calcRiverStats: Player %s - flg_r_has_position=%s, flg_r_first=%s",
                player_name,
                has_position,
                first_to_act,
            )
            self.handsplayers[player_name]["flg_r_has_position"] = has_position
            self.handsplayers[player_name]["flg_r_first"] = first_to_act

        log.debug("calcRiverStats: Completed calcRiverStats for hand ID: %s", hand.handid)

    def calcFoldToOtherRaisedStreet(self, hand: Any) -> None:
        """Calculate fold to other raised street statistics."""
        if not hasattr(self, "handsplayers"):
            return

        for i in range(5):
            if i >= len(hand.actionStreets):
                continue

            street_name = hand.actionStreets[i]
            street_actions = hand.actions.get(street_name, [])

            # Find raises on this street
            raisers = [act[0] for act in street_actions if act[1] in ["raises", "bets"]]

            if raisers:
                for player in self.handsplayers:
                    if player not in raisers:
                        # Check if they folded to a raise
                        for act in street_actions:
                            if act[0] == player and act[1] == "folds":
                                self.handsplayers[player][f"otherRaisedStreet{i}"] = True
                                self.handsplayers[player][f"foldToOtherRaisedStreet{i}"] = True
                                break

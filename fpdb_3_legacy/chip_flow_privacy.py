"""In-memory display aliases for a single Chip Flows review."""

from .i18n import gettext as _


class ReviewAliases:
    def __init__(self):
        self.players = {}
        self.hands = {}
        self.events = {}

    def reset(self, report, names):
        players = set(names)
        players.update(player for group in report.groups for edge in group.edges
                       for player in (edge.edge.source, edge.edge.target) if player is not None)
        self.players = {player: i for i, player in enumerate(sorted(players), 1)}
        hands = {b.hand_id for group in report.groups for b in group.balances}
        hands.update(hand for group in report.groups for edge in group.edges for hand in edge.hand_ids)
        self.hands = {hand: i for i, hand in enumerate(sorted(hands), 1)}
        events = {group.unit.event_id for group in report.groups if group.unit.event_id is not None}
        self.events = {event: i for i, event in enumerate(sorted(events), 1)}

    def player(self, player):
        return _("Player {number}").format(number=self.players[player]) if player in self.players else _("Player")

    def hand(self, hand):
        return _("Hand {number}").format(number=self.hands[hand]) if hand in self.hands else _("Hand")

    def event(self, event):
        return _("Event {number}").format(number=self.events[event]) if event in self.events else _("Event")

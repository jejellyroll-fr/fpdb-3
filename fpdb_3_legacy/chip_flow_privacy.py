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
        for player in sorted(players):
            self.players.setdefault(player, len(self.players) + 1)
        hands = {b.hand_id for group in report.groups for b in group.balances}
        hands.update(hand for group in report.groups for edge in group.edges for hand in edge.hand_ids)
        for hand in sorted(hands):
            self.hands.setdefault(hand, len(self.hands) + 1)
        events = {group.unit.event_id for group in report.groups if group.unit.event_id is not None}
        for event in sorted(events):
            self.events.setdefault(event, len(self.events) + 1)

    def player(self, player):
        label = _("Player")
        return f"{label} {self.players[player]}" if player in self.players else label

    def hand(self, hand):
        label = _("Hand")
        return f"{label} {self.hands[hand]}" if hand in self.hands else label

    def event(self, event):
        label = _("Tournament")
        return f"{label} {self.events[event]}" if event in self.events else label

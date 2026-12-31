"""Session samples for comparing cumulative results within two study windows."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.longitudinal_drawdown import DrawdownTrace
from fpdb_3_legacy.longitudinal_stakes import StakeMix
from fpdb_3_legacy.research_longitudinal import HandRow
from fpdb_3_legacy.research_longitudinal_series import SessionQuote, session_quotes
from fpdb_3_legacy.session_analytics import build_sessions


@dataclass(frozen=True)
class SessionSample:
    period: str
    quote: SessionQuote
    hand_ids: tuple[int, ...]
    close_bb: float | None
    unavailable_reason: str = ""
    profit_bb: float | None = None
    stake_minor: float | None = None
    stake_currency: str | None = None
    stake_status: str = "unknown"

    @property
    def key(self) -> tuple[str, int]:
        return self.period, self.quote.number

    @property
    def display_quote(self) -> SessionQuote:
        if self.close_bb is not None:
            return self.quote
        return replace(self.quote, open_bb=None, high_bb=None, low_bb=None, close_bb=None)


def session_samples(period: str, rows: Sequence[HandRow]) -> tuple[SessionSample, ...]:
    """Map each session to its hands, withholding cumulative values after a gap.

    A missing blind makes the accumulated total unknowable. Later sessions
    retain their identities and quotes, but their cumulative values stay absent.
    """
    metrics = build_sessions([row.session_row() for row in rows])
    quotes = session_quotes(rows)
    by_id = {row.hand_id: row for row in rows}
    samples = []
    complete = True
    for metric, quote in zip(metrics, quotes, strict=True):
        if metric.bb_hands != metric.hands or quote.close_bb is None:
            complete = False
        reason = "" if complete else _("A big blind is missing in this or an earlier session.")
        stakes = {(by_id[hand_id].currency, by_id[hand_id].big_blind_minor) for hand_id in metric.hand_ids}
        stake = next(iter(stakes)) if len(stakes) == 1 else None
        known_stake = stake if stake is not None and stake[1] > 0 and stake[0] != "UNKNOWN" else None
        samples.append(SessionSample(
            period, quote, metric.hand_ids, quote.close_bb if complete else None, reason,
            metric.profit_bb if metric.bb_hands == metric.hands else None,
            known_stake[1] if known_stake else None, known_stake[0] if known_stake else None,
            "known" if known_stake else "mixed" if len(stakes) > 1 else "unknown",
        ))
    return tuple(samples)


@dataclass(frozen=True)
class PairedCurves:
    before: tuple[SessionSample, ...]
    after: tuple[SessionSample, ...]
    drawdown_before: DrawdownTrace | None = None
    drawdown_after: DrawdownTrace | None = None
    stakes: tuple[StakeMix, ...] = ()

    def sample(self, period: str, number: int) -> SessionSample | None:
        """Resolve a selection within this applied comparison."""
        series = self.before if period == "A" else self.after if period == "B" else ()
        return next((sample for sample in series if sample.quote.number == number), None)

"""Operator restrictions and synthetic format checks for GG and CoinPoker."""

import datetime
import time
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.Configuration import Site
from fpdb_3_legacy.disabled_sites import allows_live_use
from fpdb_3_legacy.GGPokerSummary import GGPokerSummary
from fpdb_3_legacy.GuiAutoImport import GuiAutoImport
from tests.helpers.summary_regression import make_summary


@pytest.mark.parametrize("room", ["CoinPoker", "GGPoker"])
def test_restricted_rooms_cannot_enable_live_paths_with_old_config(room, tmp_path):
    from xml.dom.minidom import parseString

    site = Site(
        node=parseString(
            f'<site site_name="{room}" enabled="True" aux_enabled="True" screen_name="Hero"/>'
        ).documentElement
    )
    assert site.enabled
    assert not site.aux_enabled
    assert not allows_live_use(room)
    config = SimpleNamespace(
        get_supported_sites=lambda: [room, "PokerStars"],
        get_site_parameters=lambda _site: {"enabled": True},
        get_default_paths=lambda _site: {"hud-defaultPath": str(tmp_path)},
    )
    directories = GuiAutoImport._configured_import_directories(SimpleNamespace(config=config))
    assert (room, "hh") not in directories
    assert ("PokerStars", "hh") in directories


_SUMMARY = """Tournament #100000001, Synthetic Bounty, Hold'em No Limit
Buy-in: $10+$2+$10
1000 Players
Total Prize Pool: $20,000
Tournament started 2026/01/01 04:00:00
22nd : Hero, $1,234.50
"""


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="requires process timezone switching")
def test_gg_summary_uses_local_clock_and_matches_fee_and_prizes(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Paris")
    time.tzset()
    try:
        summary = make_summary(GGPokerSummary, _SUMMARY, "GGPoker", 27)
        summary.parseSummary()
        assert summary.startTime == datetime.datetime(2026, 1, 1, 3, tzinfo=datetime.UTC)
        assert (summary.buyin, summary.fee, summary.koBounty, summary.prizepool) == (2000, 200, 1000, 2000000)
        summary.addPlayer.assert_called_once_with(22, "Hero", 123450, "USD", None, None, None)
    finally:
        monkeypatch.undo()
        time.tzset()


@pytest.mark.parametrize("separator", ["\n", "\n\n", "\r\n\r\n"])
def test_gg_multiple_summaries_keep_duplicate_order(separator):
    # A repeated tournament is kept in source order for the importer to resolve.
    first = _SUMMARY.rstrip()
    second = first.replace("$1,234.50", "$99")
    third = first.replace("#100000001", "#100000002")
    text = separator.join((first, second, third))
    parts = GGPokerSummary.re_split_tourneys.split(text)
    assert [part.splitlines()[0] for part in parts] == [
        first.splitlines()[0],
        second.splitlines()[0],
        third.splitlines()[0],
    ]
    assert "$99" in parts[1] and "$1,234.50" in parts[0]

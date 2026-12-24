"""Independent iPoker settlement checks. All hands in this file are constructed."""

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from defusedxml import ElementTree

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.iPoker.accounting import apply_player_awards, validate_cashout_accounting
from fpdb_3_legacy.iPoker.base import iPoker

HEADER = """<?xml version="1.0" encoding="utf-8"?>
<session sessioncode="100">
 <general>
  <mode>real</mode><gametype>Holdem NL</gametype>
  <tablename>Example</tablename><tablecurrency>EUR</tablecurrency>
  <smallblind>€0.01</smallblind><bigblind>€0.02</bigblind>
  <gamecount>1</gamecount><startdate>2025-12-09 21:00:00</startdate>
  <currency>EUR</currency><nickname>Alpha</nickname><tablesize>6</tablesize>
 </general>
"""
GAME = """<game gamecode="101">
 <general><startdate>2025-12-09 21:01:00</startdate><players>
  <player seat="1" name="Alpha" chips="€1" dealer="1" bet="€0.02" win="€0.02" cashout="1" cashout_fee="€0.01"/>
  <player seat="2" name="Beta" chips="€1" dealer="0" bet="€0.02" win="€0.03" rakeamount="€0.01"/>
 </players></general>
 <round no="0">
  <action no="1" player="Alpha" sum="€0.01" type="1"/>
  <action no="2" player="Beta" sum="€0.02" type="2"/>
 </round>
 <round no="1">
  <cards player="Alpha" type="Pocket">SA HK</cards>
  <cards player="Beta" type="Pocket">D2 C2</cards>
  <action no="3" player="Alpha" sum="€0.01" type="3"/>
  <action no="4" player="Beta" sum="€0" type="4"/>
 </round>
 <round no="2"><cards type="Flop">S3 H4 D5</cards></round>
 <round no="3"><cards type="Turn">C6</cards></round>
 <round no="4"><cards type="River">D7</cards></round>
</game></session>"""


def isolated_config(tmp_path):
    config_file = tmp_path / "config.xml"
    config_file.write_bytes(Path("HUD_config.xml.example").read_bytes())
    config = Config(file=str(config_file))
    params = config.get_db_parameters().copy()
    params.update(
        {
            "db-backend": 4,
            "db-server": "sqlite",
            "db-databaseName": str(tmp_path / "test.sqlite3"),
            "db-host": "",
            "db-user": "",
            "db-password": "",
            "db-path": "",
        }
    )
    config.get_db_parameters = lambda: params
    return config


def parse_game(tmp_path, game=GAME):
    path = tmp_path / "session.xml"
    path.write_text(HEADER + game, encoding="utf-8")
    parser = iPoker(isolated_config(tmp_path), in_path=str(path), autostart=False)
    return parser.processHand(parser.allHandsAsList()[0])


def test_cashout_is_separate_from_contested_award(tmp_path):
    hand = parse_game(tmp_path)
    assert hand.cashedOut
    assert hand.cashOutAmounts == {"Alpha": Decimal("0.02")}
    assert hand.cashOutFees == {"Alpha": Decimal("0.01")}
    assert hand.totalcollected == Decimal("0.03")
    assert hand.totalpot == Decimal("0.04")
    assert hand.rake == Decimal("0.01")
    assert hand.collectees == {"Alpha": Decimal("0.02"), "Beta": Decimal("0.03")}


class SettlementHand:
    # The fake implements the legacy Hand interface, including its names.
    # pylint: disable=invalid-name,too-many-instance-attributes
    """Capture the calls to the Hand award API without using parser output as an oracle."""

    def __init__(self):
        self.cashedOut = False
        self.cashOutFees = {}
        self.cashOutAmounts = {}
        self.collectees = {}
        self.koCounts = {}
        self.koWinnings = {}
        self.isProgressive = False
        self.ipokerKnockouts = []
        self.ipokerReportedRake = None
        self.rake = Decimal(0)
        self.awards = {}
        self.totalcollected = Decimal(0)
        self.handid = "101"
        self.pot = SimpleNamespace(committed={}, common={}, stp=Decimal(0))

    def addCollectPot(self, player, pot):
        self.awards[player] = self.awards.get(player, Decimal(0)) + Decimal(pot)
        self.collectees[player] = self.awards[player]
        self.totalcollected += Decimal(pot)

    def addCashOutPot(self, player, pot):
        self.cashOutAmounts[player] = self.cashOutAmounts.get(player, Decimal(0)) + Decimal(pot)
        self.collectees[player] = self.cashOutAmounts[player]


def source_entries(xml):
    # Independent XML oracle for these constructed records.
    root = ElementTree.fromstring(xml)
    return [(dict(p.attrib), [dict(k.attrib) for k in p.findall("knockout")]) for p in root.findall("player")]


def source_money(value, _field, _seat):
    # Fixtures in these unit tests use unambiguous EUR decimal amounts.
    return value.removeprefix("€").replace(",", ".")


def test_pko_recipient_and_cash_are_separate_from_pot():
    xml = """<players>
      <player seat="1" name="Winner" win="€40">
        <knockout kicked="Eliminated" tobalance="€11.38" tobounty="€11.37"/>
      </player>
      <player seat="2" name="Eliminated" win="€0"/>
      <player seat="3" name="Other" win="€0"/>
    </players>"""
    hand = SettlementHand()
    apply_player_awards(hand, source_entries(xml), source_money)
    assert hand.totalcollected == Decimal("40")
    assert hand.koCounts == {"Winner": 1}
    assert hand.koWinnings == {"Winner": 1138}
    assert hand.ipokerKnockouts == [("Winner", "Eliminated", Decimal("11.38"), Decimal("11.37"))]
    assert hand.isProgressive
    # The reinvestment is an increment, not a known ending bounty.
    assert not hasattr(hand, "endBounty")


def test_board_allocations_are_not_added_to_aggregate_awards():
    xml = """<players>
      <player seat="1" name="One" win="€7.64" board1win="€3.82" board2win="€3.82" rakeamount="€0.50"/>
      <player seat="2" name="Two" win="€0" board1win="€0" board2win="€0"/>
    </players>"""
    hand = SettlementHand()
    apply_player_awards(hand, source_entries(xml), source_money)
    assert hand.awards["One"] == hand.totalcollected == Decimal("7.64")
    assert hand.ipokerReportedRake == Decimal("0.50")


@pytest.mark.parametrize("fee", [None, "€0", "€0.01"])
def test_cashout_fee_is_optional_and_never_rake(fee):
    fee_attr = f' cashout_fee="{fee}"' if fee is not None else ""
    xml = f"""<players>
      <player seat="1" name="Seller" win="€0.02" cashout="1"{fee_attr}/>
      <player seat="2" name="Winner" win="€0.03" rakeamount="€0.01"/>
    </players>"""
    hand = SettlementHand()
    apply_player_awards(hand, source_entries(xml), source_money)
    hand.pot.committed = {"Seller": Decimal("0.02"), "Winner": Decimal("0.02")}
    validate_cashout_accounting(hand)
    assert hand.rake == Decimal("0.01")
    assert hand.totalcollected == Decimal("0.03")
    assert hand.cashOutAmounts == {"Seller": Decimal("0.02")}
    assert hand.cashOutFees == ({} if fee is None else {"Seller": Decimal(fee[1:])})


def test_unexplained_cashout_rake_is_rejected():
    xml = """<players>
      <player seat="1" name="Seller" win="€0.02" cashout="1"/>
      <player seat="2" name="Winner" win="€0.05" rakeamount="€0.01"/>
    </players>"""
    hand = SettlementHand()
    apply_player_awards(hand, source_entries(xml), source_money)
    hand.pot.committed = {"Seller": Decimal("0.02"), "Winner": Decimal("0.02")}
    with pytest.raises(FpdbParseError, match="exceed pot"):
        validate_cashout_accounting(hand)
    hand.totalcollected = Decimal("0.02")
    with pytest.raises(FpdbParseError, match="rake mismatch"):
        validate_cashout_accounting(hand)


def test_knockout_unknown_or_duplicate_victim_is_rejected():
    for children in (
        '<knockout kicked="Missing" tobalance="€1"/>',
        '<knockout kicked="Loser" tobalance="€1"/><knockout kicked="Loser" tobalance="€1"/>',
    ):
        xml = f'<players><player seat="1" name="Winner" win="€0">{children}</player><player seat="2" name="Loser" win="€0"/></players>'
        with pytest.raises(FpdbParseError, match="knockout"):
            apply_player_awards(SettlementHand(), source_entries(xml), source_money)


def test_distinct_knockouts_accumulate_cash_without_counting_bounty_as_profit():
    xml = """<players>
      <player seat="1" name="Winner" win="€100">
        <knockout kicked="Second" tobalance="€4.01" tobounty="€4"/>
        <knockout kicked="Third" tobalance="€5.02" tobounty="€5"/>
      </player>
      <player seat="2" name="Second" win="€0"/>
      <player seat="3" name="Third" win="€0"/>
    </players>"""
    hand = SettlementHand()
    apply_player_awards(hand, source_entries(xml), source_money)
    assert hand.koCounts == {"Winner": 2}
    assert hand.koWinnings == {"Winner": 903}
    assert hand.totalcollected == Decimal("100")


def test_pko_import_and_reimport_persists_cash_bounty_and_type(tmp_path):
    config = isolated_config(tmp_path)
    db = Database(config)
    db.recreate_tables()
    header = HEADER.replace(
        "<currency>EUR</currency>",
        "<currency>EUR</currency><tournamentcode>12345</tournamentcode>"
        "<tournamentname>Example PKO</tournamentname><buyin>€1 + €1 + €0.10</buyin>"
        "<totalbuyin>€2.10</totalbuyin><place>2</place><win>€0</win>",
    )
    game = GAME.replace(' win="€0.02" cashout="1" cashout_fee="€0.01"', ' win="€0"')
    game = game.replace(
        'win="€0.03" rakeamount="€0.01"/>',
        'win="€0.04"><knockout kicked="Alpha" tobalance="€11.38" tobounty="€11.37"/></player>',
    )
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    try:
        for name in ("first.xml", "second.xml"):
            path = tmp_path / name
            path.write_text(header + game, encoding="utf-8")
            importer.addImportFile(str(path), "iPoker")
            importer.runImport()
        cursor = db.get_cursor()
        cursor.execute("SELECT COUNT(*) FROM Hands")
        assert cursor.fetchone()[0] == 1
        cursor.execute("SELECT knockout, progressive FROM TourneyTypes")
        assert tuple(cursor.fetchone()) == (1, 1)
        cursor.execute(
            "SELECT p.name, tp.koCount, tp.koWinnings FROM TourneysPlayers tp "
            "JOIN Players p ON p.id=tp.playerId WHERE tp.koCount > 0"
        )
        assert [tuple(row) for row in cursor.fetchall()] == [("Beta", 1, 1138)]
    finally:
        db.close_connection()


def test_cashout_import_and_reimport_persists_fee_once(tmp_path):
    config = isolated_config(tmp_path)
    db = Database(config)
    db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    try:
        for name in ("first.xml", "second.xml"):
            path = tmp_path / name
            path.write_text(HEADER + GAME, encoding="utf-8")
            importer.addImportFile(str(path), "iPoker")
            importer.runImport()
        cursor = db.get_cursor()
        cursor.execute("SELECT COUNT(*) FROM Hands")
        assert cursor.fetchone()[0] == 1
        cursor.execute("SELECT p.name, hc.amount, hc.fee FROM HandsCashout hc JOIN Players p ON p.id=hc.playerId")
        rows = cursor.fetchall()
        assert [(name, Decimal(str(amount)), Decimal(str(fee))) for name, amount, fee in rows] == [
            ("Alpha", Decimal("0.02"), Decimal("0.01")),
        ]
    finally:
        db.close_connection()

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.import_recovery_journal import capture_record
from fpdb_3_legacy.import_recovery_preview import preview_recovery
from fpdb_3_legacy.import_recovery_stars import stars_recovery_parser
from tests.test_stars_room_boundaries_2163 import history


def test_real_stars_parser_preview_keeps_source_and_identity(tmp_path, legacy_config, caplog):
    source = tmp_path / "private.txt"
    data = history("PokerStars", "0001001").encode()
    source.write_bytes(data)
    record = capture_record(source, "PokerStars", 0, len(data), "utf-8", "PokerStars", "stars-r0",
                            "parse_error", "rejected")
    declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE, id_namespace="PokerStars")
    parser = stars_recovery_parser(legacy_config, declaration)
    calls = []

    def lookup(*key):
        calls.append(key)
        return ()

    result = preview_recovery(record, parser, lookup, parser_name="PokerStars", parser_version="stars-r1")
    assert result.status == "recoverable"
    assert calls == [("PokerStars", "PokerStars.COM", "0001001", 1)]
    assert result.new.room == "PokerStars.COM"
    assert result.new.units == "USD"
    assert result.new.returns and result.new.winnings
    assert source.read_bytes() == data
    assert "Aster" not in caplog.text and "Beryl" not in caplog.text


def test_real_adapter_refuses_unverified_mixed_and_unsupported_sources(legacy_config):
    data = history("PokerStars", 1001).encode()
    assert stars_recovery_parser(legacy_config, None)(data, "utf-8").status == "unsupported"
    declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE, id_namespace="PokerStars")
    parse = stars_recovery_parser(legacy_config, declaration)
    assert parse(data + data, "utf-8").status == "unsupported"
    assert parse(data.replace(b"Hold'em No Limit", b"Unknown No Limit"), "utf-8").status == "rejected"


def test_real_adapter_rejects_incomplete_or_invalid_settlement(legacy_config):
    data = history("PokerStars", 1001).encode()
    declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE, id_namespace="PokerStars")
    parse = stars_recovery_parser(legacy_config, declaration)
    assert parse(data, "utf-8").status == "accepted"
    missing = data.replace(b"Beryl collected $0.10 from pot\n", b"").replace(
        b"Seat 2: Beryl collected ($0.10)\n", b""
    )
    assert parse(missing, "utf-8").status != "accepted"
    assert parse(data.replace(b"$10.00 in chips", b"$1.2.3 in chips"), "utf-8").status == "rejected"


def test_real_adapter_accepts_leading_byte_order_mark(legacy_config):
    data = ("\ufeff" + history("PokerStars", 1001)).encode("utf-16-be")
    declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE, id_namespace="PokerStars")
    assert stars_recovery_parser(legacy_config, declaration)(data, "utf-16-be").status == "accepted"

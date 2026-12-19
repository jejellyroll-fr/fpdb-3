"""Copy-paste-ready forum text for a public replay spot (#1119).

The hand body under test is render_export() of the same PublicHandView the
visual preview shows (built through prefix_view, #1113), over real parsed
hands and the Replayer's own timeline -- so the amounts, seat aliases and
truncation asserted here are the preview's, by construction.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest

from fpdb_3_legacy.replay_context import ReplayContexts
from fpdb_3_legacy.replay_forum import ForumCopy, ForumOptions, ForumRefused, forum_copy, spot_forum_copy
from fpdb_3_legacy.replay_prefix import decision_cutoff, prefix_view
from fpdb_3_legacy.replay_share import build_export_view, render_export
from tests.helpers import analytics_golden as golden

ROOT = Path(__file__).resolve().parents[1]
STARS = ROOT / "regression-test-files" / "cash" / "Stars"

HOLDEM = STARS / "Flop" / "NLHE-9max-USD-0.25-0.50-200801.4.way.split.unequal.rake.txt"
STUD_HI_LO = STARS / "Stud" / "7-StudHL-USD-0.04-0.08-200911.txt"

LINK = "https://forum.example/t/123"
IMAGE = "https://img.example/spot.png"


# -- building hands, timelines and cutoffs ------------------------------------------------------------


@pytest.fixture(scope="module")
def config(tmp_path_factory: Any) -> Any:
    return golden.build_config(tmp_path_factory.mktemp("replay-forum"))


def parse(config: Any, path: Path, index: int = 0) -> Any:
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    hand = PokerStars(config=config, in_path=str(path), autostart=True).getProcessedHands()[index]
    hand.stats.getStats(hand)
    return hand


def replay_model(hand: Any) -> Any:
    """The Replayer's timeline for ``hand``, built by the Replayer's own code (no widget)."""
    from fpdb_3_legacy.GuiReplayer import GuiReplayer

    replayer = GuiReplayer.__new__(GuiReplayer)  # pylint: disable=no-value-for-parameter
    replayer._format_hand_info = lambda _hand: ""
    return GuiReplayer._build_replay_model(replayer, hand)


def frame_waiting(contexts: ReplayContexts, **wanted: Any) -> Any:
    for context in contexts.all():
        next_action = context.next_action
        if next_action is not None and all(getattr(next_action, key) == value for key, value in wanted.items()):
            return context
    raise AssertionError(f"no frame waiting for {wanted}")


@pytest.fixture(scope="module")
def spot(config: Any) -> tuple[Any, Any, Any]:
    """A hold'em hand, its timeline, and a cutoff at the first turn decision."""
    hand = parse(config, HOLDEM)
    model = replay_model(hand)
    contexts = ReplayContexts(hand, model.states, model.steps)
    context = frame_waiting(contexts, street="TURN", street_action_no=1)
    cutoff = decision_cutoff(hand, model.states, model.steps, context.frame_index)
    return hand, model, cutoff


# -- the hand body matches the visual preview ----------------------------------------------------------


def test_hand_body_matches_the_visual_preview(spot: tuple[Any, Any, Any]) -> None:
    hand, _model, cutoff = spot
    view = prefix_view(hand, cutoff)
    post = forum_copy(view)
    for fmt in ("text", "markdown", "bbcode"):
        assert render_export(view, fmt).rstrip("\n") in getattr(post, fmt)


def test_amounts_and_seat_aliases_match_the_preview(spot: tuple[Any, Any, Any]) -> None:
    hand, _model, cutoff = spot
    view = prefix_view(hand, cutoff)
    post = forum_copy(view)
    preview_lines = render_export(view, "text").splitlines()
    seat_lines = [line for line in preview_lines if line.startswith(("Hero", "Villain"))]
    assert seat_lines and any("$" in line for line in seat_lines)  # aliases and amounts are really there
    for line in seat_lines:
        assert line in post.text
        assert line in post.bbcode
    assert "Hero" in post.markdown and "Villain 1" in post.markdown


def test_truncation_matches_the_preview(spot: tuple[Any, Any, Any]) -> None:
    hand, _model, cutoff = spot
    assert cutoff.street == "TURN"
    post = spot_forum_copy(hand, cutoff)
    for body in (post.text, post.markdown, post.bbcode):
        assert "Turn" in body  # the cutoff street opens as a phase marker
        assert "River" not in body  # nothing after the cutoff
        assert "Summary" not in body  # no ending


# -- user-supplied parts: link, note, image ------------------------------------------------------------


def test_link_is_embedded_per_format(spot: tuple[Any, Any, Any]) -> None:
    hand, _model, cutoff = spot
    post = spot_forum_copy(hand, cutoff, ForumOptions(link=LINK))
    assert f"Link: {LINK}" in post.text
    assert f"[{LINK}](<{LINK}>)" in post.markdown
    assert f"[url={LINK}]{LINK}[/url]" in post.bbcode


def test_note_is_escaped_per_format(spot: tuple[Any, Any, Any]) -> None:
    hand, _model, cutoff = spot
    note = "Thoughts? [b]bold[/b] and [click](https://evil.example) *star*"
    post = spot_forum_copy(hand, cutoff, ForumOptions(note=note))
    # bbcode: brackets become entities, so no tag can open.
    assert "&#91;b&#93;bold&#91;/b&#93;" in post.bbcode
    assert "[b]bold[/b]" not in post.bbcode
    # markdown: brackets are backslash-escaped, so no live link forms.
    assert "\\[click\\]" in post.markdown
    assert "[click](https://evil.example)" not in post.markdown
    assert "\\*star\\*" in post.markdown
    # text: the plain-text fallback carries the note unescaped (no markup to escape).
    assert note in post.text


def test_note_with_control_characters_is_refused(spot: tuple[Any, Any, Any]) -> None:
    hand, _model, cutoff = spot
    with pytest.raises(ForumRefused, match="control"):
        spot_forum_copy(hand, cutoff, ForumOptions(note="line one\nline two"))


def test_public_image_url_is_embedded(spot: tuple[Any, Any, Any]) -> None:
    hand, _model, cutoff = spot
    post = spot_forum_copy(hand, cutoff, ForumOptions(image=IMAGE))
    assert f"Image: {IMAGE}" in post.text
    assert f"![spot](<{IMAGE}>)" in post.markdown
    assert f"[img]{IMAGE}[/img]" in post.bbcode
    assert "Attach the exported PNG" not in post.bbcode  # no attach note when an image is linked


def test_no_image_means_attach_note_and_no_image_tag(spot: tuple[Any, Any, Any]) -> None:
    hand, _model, cutoff = spot
    post = spot_forum_copy(hand, cutoff)
    assert "Attach the exported PNG" in post.text
    assert "*Attach the exported PNG" in post.markdown
    assert "[i]Attach the exported PNG" in post.bbcode
    assert "[img]" not in post.bbcode  # no unusable image link is ever emitted
    assert "![" not in post.markdown


# -- validation: never local paths, private identifiers or unusable links -------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        "/home/user/secret.txt",  # an absolute local path
        "C:\\Users\\x\\hand.txt",  # a Windows local path
        "file:///etc/passwd",  # a local file URL
        "ftp://files.example/x",  # a non-web scheme
        "javascript:alert(1)",  # a script scheme
        "//example.com/x",  # scheme-relative
        "example.com/x",  # no scheme at all
        "https://user:pass@example.com/",  # credentials are private identifiers
        "https://localhost/x",  # a local host
        "https://printer.local/x",  # a local network name
        "https://127.0.0.1/x",  # loopback
        "https://127.1/x",  # abbreviated loopback spelling
        "https://2130706433/x",  # integer-form loopback spelling
        "https://0x7f.1/x",  # hexadecimal loopback spelling
        "https://0177.0.0.1/x",  # octal loopback spelling
        "https://localhost./x",  # a trailing-dot local host
        "https://127.0.0.1./x",  # a trailing-dot loopback address
        "https://256.1.1.1/x",  # a malformed numeric host
        "https://192.168.1.5/x",  # a private address
        "https://10.0.0.1/x",  # a private address
        "https://example.com:bad/x",  # a non-numeric port
        "https://example.com:99999/x",  # an out-of-range port
        "https://[::1/x",  # an unparseable URL
        "https://example.com／x",  # a fullwidth solidus: urlsplit itself refuses it
        "https://example.com/a]b",  # a markup breaker
        "https://example.com/a b",  # whitespace
        "",
    ],
)
def test_unusable_links_are_refused(spot: tuple[Any, Any, Any], bad: str) -> None:
    hand, _model, cutoff = spot
    with pytest.raises(ForumRefused):
        spot_forum_copy(hand, cutoff, ForumOptions(link=bad))
    with pytest.raises(ForumRefused):
        spot_forum_copy(hand, cutoff, ForumOptions(image=bad))


def test_a_valid_explicit_port_is_accepted(spot: tuple[Any, Any, Any]) -> None:
    hand, _model, cutoff = spot
    post = spot_forum_copy(hand, cutoff, ForumOptions(link="https://example.com:8443/spot"))
    assert "https://example.com:8443/spot" in post.text
    assert "https://example.com:8443/spot" in post.bbcode


def test_options_types_are_checked() -> None:
    with pytest.raises(ValueError, match="link"):
        ForumOptions(link=123)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="note"):
        ForumOptions(note=b"bytes")  # type: ignore[arg-type]


def test_forum_copy_refuses_a_raw_hand(spot: tuple[Any, Any, Any]) -> None:
    hand, _model, _cutoff = spot
    with pytest.raises(TypeError, match="PublicHandView"):
        forum_copy(hand)  # type: ignore[arg-type]  # a raw hand never reaches an encoder


def test_plain_text_fallback(spot: tuple[Any, Any, Any]) -> None:
    hand, _model, cutoff = spot
    post = spot_forum_copy(hand, cutoff)
    assert isinstance(post, ForumCopy)
    assert post.for_format("bbcode") == post.bbcode
    assert post.for_format("markdown") == post.markdown
    assert post.for_format("text") == post.text
    assert post.for_format("html") == post.text  # anything unrendered falls back to plain text
    assert post.for_format("") == post.text


# -- privacy --------------------------------------------------------------------------------------------


def test_no_private_identifiers_in_any_output(spot: tuple[Any, Any, Any]) -> None:
    hand, _model, cutoff = spot
    hand.handid = "SECRET-HAND-ID"
    hand.sitename = "SecretSite"
    hand.handText = "SECRET HISTORY TEXT"
    try:
        post = spot_forum_copy(hand, cutoff, ForumOptions(link=LINK, note="a public note"))
    finally:
        del hand.handid, hand.sitename, hand.handText
    for body in (post.text, post.markdown, post.bbcode, post.for_format("html")):
        assert "SECRET" not in body
        assert "SecretSite" not in body


# -- the documented examples ----------------------------------------------------------------------------


def test_stud8_question_copy(config: Any) -> None:
    """The docs' Stud8 example: a sixth-street question with a note and a link."""
    hand = parse(config, STUD_HI_LO)
    assert hand.gametype.get("category") == "studhilo"
    model = replay_model(hand)
    contexts = ReplayContexts(hand, model.states, model.steps)
    context = frame_waiting(contexts, street="SIXTH")
    cutoff = decision_cutoff(hand, model.states, model.steps, context.frame_index)
    post = spot_forum_copy(hand, cutoff, ForumOptions(link=LINK, note="What would you do on sixth street?"))
    assert "7 Card Stud Hi/Lo" in post.bbcode  # the game title
    assert "What would you do on sixth street?" in post.bbcode
    assert f"[url={LINK}]" in post.bbcode
    assert "6th street" in post.bbcode
    assert "7th street" not in post.bbcode  # the future street stays out
    assert not post.bbcode.count("[img]")  # no image link without a public image URL


def test_completed_hand_copy(config: Any) -> None:
    """The docs' completed-hand example: the full view, summary and all."""
    hand = parse(config, HOLDEM)
    view = build_export_view(hand)  # a completed hand keeps its results
    assert view.winnings
    post = forum_copy(view, ForumOptions(note="Final table bubble hand - how would you play it?"))
    for body in (post.text, post.markdown, post.bbcode):
        assert "Summary" in body
        assert "Final table bubble hand" in body
    assert post.for_format("bbcode") == post.bbcode
    assert build_export_view(copy.deepcopy(hand)) == view  # the source hand is untouched

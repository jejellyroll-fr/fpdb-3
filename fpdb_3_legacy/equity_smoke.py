"""Smoke-test the native equity backend in a frozen FPDB build.

Run with ``fpdb --run-module fpdb_3_legacy.equity_smoke``. Keeping this check
inside the packaged application verifies the installed distribution version,
the native API, and known Hold'em and PLO5 results.
"""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

from fpdb_3_legacy.equity import PokerEvalBackend, calculate_equity, load_poker_eval

PINNED_POKER_EVAL_VERSION = "1.3.6"


def _check_hand(
    backend: PokerEvalBackend,
    game: str,
    pockets: list[list[str]],
    board: list[str],
    expected: tuple[int, int],
) -> None:
    result = calculate_equity(game, pockets, board, backend=backend)
    equities = tuple(player.equity for player in result.players)
    if equities != expected:
        msg = f"Unexpected {game} smoke-test equities: {equities!r} (expected {expected!r})"
        raise SystemExit(msg)


def main() -> None:
    backend = load_poker_eval()
    if backend is None:
        msg = "pypoker-eval could not be loaded from the packaged application"
        raise SystemExit(msg)

    try:
        installed_version = version("pypoker-eval")
    except PackageNotFoundError as exc:
        raise SystemExit("pypoker-eval distribution metadata is missing from the package") from exc
    if installed_version != PINNED_POKER_EVAL_VERSION:
        msg = f"Packaged pypoker-eval is {installed_version}, expected {PINNED_POKER_EVAL_VERSION}"
        raise SystemExit(msg)

    missing_api = [name for name in ("poker_eval", "best", "card2string", "winners") if not callable(getattr(backend, name, None))]
    if missing_api:
        raise SystemExit(f"Packaged pypoker-eval is missing API methods: {', '.join(missing_api)}")

    _check_hand(
        backend,
        "holdem",
        [["As", "Ad"], ["Ks", "Kh"]],
        ["2c", "3d", "7h", "9s", "Jc"],
        (1, 0),
    )
    _check_hand(
        backend,
        "omaha",
        [["7s", "As", "Ad", "4h", "Jc"], ["5h", "4d", "7h", "6c", "3h"]],
        ["4s", "5s", "Tc", "Qc", "8c"],
        (0, 1),
    )

    print(f"pypoker-eval packaged backend {installed_version}: Hold'em and PLO5 passed")


if __name__ == "__main__":
    main()

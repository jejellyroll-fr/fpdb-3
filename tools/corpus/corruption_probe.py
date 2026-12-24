"""Corruption probe: inject inconsistencies into PHH hands and prove the chain catches them (#380).

The differential chain -- fpdb's importer verifying a hand's declared money against
its own derivation, then both engines deriving the same result independently
(:mod:`fpdb_3_legacy.pokerkit_diff`) -- is only trustworthy if it actually catches
broken hands. This probe answers that empirically: it mutates real corpus hands in
deterministic ways that break their internal consistency, re-plays every mutation
through the chain, and reports what was caught and what was missed. A mutated hand
that still classifies ``match``, or that makes fpdb crash (``fpdb-error``), is a
**missed detection**: a candidate fpdb bug, reported with its hand id for triage.

Corruption classes (a hand the class does not apply to records ``skipped``):

- ``winnings-inflated`` -- add a chip to the winner's declared winnings.
- ``winnings-misattributed`` -- move the declared winnings from the winner to a loser.
- ``action-dropped`` -- remove one player action (a call, else a raise, else a fold).
- ``action-duplicated`` -- repeat one raise (a repeated raise is illegal per the
  importer's own rules; hands without a raise are skipped).
- ``blind-altered`` -- add a chip to a blind whose owner folds preflop without
  calling, on a hand that declares a result. Measured consistency cases, all
  skipped: a blind absorbed by a later call or raise total changes nothing, and
  on a hand declaring no result a standing blind bump only changes the derived
  pot, which both engines derive identically.
- ``finishing-stacks-altered`` -- add a chip to one declared finishing stack.
- ``starting-stack-altered`` -- add a chip to one starting stack, on hands that declare
  ``finishing_stacks``. Measured to be declaration-dependent: on a winnings-declaring
  hand the bump keeps the document consistent (net payoffs are invariant to it, so
  ``match`` is the correct outcome, not a missed detection), while on a
  ``finishing_stacks`` hand it breaks chip conservation and is caught. The class
  therefore applies only where it breaks consistency and records ``skipped`` elsewhere;
  the design draft listed it unconditionally and measurement corrected that.

Informational classes (recorded, never judged -- they do not affect the exit code).
Whether these mutations break consistency depends on hand semantics the probe does
not evaluate, so a ``match`` here is not counted as a missed detection:

- ``action-amount-altered`` -- add a chip to a raise another player calls. Measured
  absorption cases, all consistent: an uncalled raise is returned whole (skipped by
  the called-raise targeting), a raise in a raise war is absorbed by the final call
  total, and on a chopped pot both callers commit the extra chip and split it back.
- ``board-card-swapped`` -- replace one board card with an unused card (showdown
  hands). Whether the swap breaks the declared result depends on hand rankings:
  measured on the registered corpus, most swaps leave the winner unchanged or the
  showdown decided by mucks.

Controls (a failure here is a probe bug, not an fpdb bug):

- ``noop-rerender`` -- re-render the document without mutating it; must reproduce the
  original outcome exactly (this is also the per-hand render-fidelity gate).
- ``consistent-mutation`` -- scale every money field and action amount by two; both
  engines must still agree.

Only hands whose original outcome is ``match`` are probed: corrupting a hand the
chain already refuses or diverges on proves nothing, and those are counted as
``skipped-original``. Before any mutation, the unmutated document is re-rendered and
re-played; a hand whose re-render changes the outcome is counted
``renderer-unfaithful`` and excluded, so renderer artifacts never masquerade as
missed detections.

The selection is a seeded sample of the corpus files (default seed 20261219), so a
run is byte-identical across machines. The report is JSON: per-hand records plus a
per-class summary of caught / missed / skipped, control-pass / control-fail, and
plain outcome counts for the informational class. Only catch-class misses and
control failures affect the exit code.

Usage, from the repository root (PokerKit installed, it is not a dependency)::

    uv run --no-project --with pokerkit python -m tools.corpus.corruption_probe \
        --corpus phh-dataset-v4 --limit 200 --output /tmp/probe.json

``--corpus`` takes a registry id or a plain directory of ``.phh`` files. The exit
code is 0 when every applicable corruption was caught and every control passed, 1
when any detection was missed or any control failed, and 2 on usage errors or when
PokerKit is unavailable.
"""

from __future__ import annotations

import argparse
import copy
import json
import random
import re
import sys
import tomllib
from collections.abc import Callable, Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any

from tools.corpus import fetch

_CBR_RE = re.compile(r"^(?P<player>p\d+) cbr (?P<amount>\S+)$")
_PB_RE = re.compile(r"^(?P<player>p\d+) pb (?P<amount>\S+)$")
_BOARD_RE = re.compile(r"^d db (?P<cards>\S+)$")
_DEAL_RE = re.compile(r"^d (?:dh|db)(?:\s+p\d+)?\s+(?P<cards>\S+)$")
_CALL_RE = re.compile(r"^p\d+ cc$")
_FOLD_RE = re.compile(r"^p\d+ f$")
_SHOWDOWN_RE = re.compile(r"^p\d+ sm\b")
_RANKS = "23456789TJQKA"
_SUITS = "cdhs"

CATCH_CLASSES = (
    "winnings-inflated",
    "winnings-misattributed",
    "action-dropped",
    "action-duplicated",
    "blind-altered",
    "finishing-stacks-altered",
    "starting-stack-altered",
)
CONTROL_CLASSES = ("noop-rerender", "consistent-mutation")
INFORMATIONAL_CLASSES = ("action-amount-altered", "board-card-swapped")
ALL_CLASSES = CATCH_CLASSES + CONTROL_CLASSES + INFORMATIONAL_CLASSES

#: Money arrays scaled whole by the consistent-mutation control.
_MONEY_KEYS = ("starting_stacks", "antes", "blinds_or_straddles", "winnings", "finishing_stacks")
#: Scalar money fields scaled whole by the consistent-mutation control (stud games
#: carry bring_in / small_bet / big_bet instead of blinds and min_bet).
_MONEY_SCALARS = ("min_bet", "bring_in", "small_bet", "big_bet")


def _decimal(value: Any) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


def _number(value: Decimal) -> int | float:
    """The TOML number form of a Decimal: an int when integral, else a float."""
    return int(value) if value == int(value) else float(value)


def _bumped(value: Any, delta: Decimal) -> int | float:
    return _number(_decimal(value) + delta)


def _rewrite_amount(action: str, pattern: re.Pattern[str], transform: Callable[[Decimal], Decimal]) -> str:
    """Rewrite the amount token of an action string under *transform*."""
    match = pattern.match(action)
    if match is None:
        raise ValueError(f"not an amount action: {action!r}")
    amount = transform(_decimal(match.group("amount")))
    return action[: match.start("amount")] + f"{amount:f}" + action[match.end("amount") :]


def _first_action(data: Mapping[str, Any], pattern: re.Pattern[str]) -> int | None:
    """The index of the first action string matching *pattern*, if any."""
    for index, action in enumerate(data.get("actions", [])):
        if isinstance(action, str) and pattern.match(action.strip()):
            return index
    return None


def _mutate_winnings_inflated(data: dict[str, Any]) -> dict[str, Any] | None:
    winnings = data.get("winnings")
    if not isinstance(winnings, list) or not winnings:
        return None
    winner = max(range(len(winnings)), key=lambda i: _decimal(winnings[i]))
    if _decimal(winnings[winner]) <= 0:
        return None
    mutated = copy.deepcopy(data)
    mutated["winnings"][winner] = _bumped(winnings[winner], Decimal(1))
    return mutated


def _mutate_winnings_misattributed(data: dict[str, Any]) -> dict[str, Any] | None:
    winnings = data.get("winnings")
    if not isinstance(winnings, list) or len(winnings) < 2:
        return None
    winner = max(range(len(winnings)), key=lambda i: _decimal(winnings[i]))
    loser = min(range(len(winnings)), key=lambda i: _decimal(winnings[i]))
    if winner == loser or _decimal(winnings[winner]) <= 0:
        return None
    mutated = copy.deepcopy(data)
    moved = _decimal(winnings[winner])
    mutated["winnings"][winner] = 0
    mutated["winnings"][loser] = _number(_decimal(winnings[loser]) + moved)
    return mutated


def _called_raise_index(data: Mapping[str, Any]) -> int | None:
    """The index of a raise another player calls on the same street, if any.

    Only a called raise breaks consistency when bumped: an uncalled raise is
    returned whole, so bumping it changes nothing (measured on the corpus).
    A ``cc`` by a different player after a raise on the same street is a call --
    one cannot check facing a raise.
    """
    actions = data.get("actions", [])
    last_raise: tuple[int, str] | None = None
    for index, action in enumerate(actions):
        if not isinstance(action, str):
            continue
        stripped = action.strip()
        if _DEAL_RE.match(stripped):
            last_raise = None
            continue
        raise_match = _CBR_RE.match(stripped)
        if raise_match:
            last_raise = (index, raise_match.group("player"))
            continue
        call_match = re.match(r"^(?P<player>p\d+) cc$", stripped)
        if call_match and last_raise is not None and call_match.group("player") != last_raise[1]:
            return last_raise[0]
    return None


def _mutate_action_amount_altered(data: dict[str, Any]) -> dict[str, Any] | None:
    index = _called_raise_index(data)
    if index is None:
        return None
    mutated = copy.deepcopy(data)
    action = mutated["actions"][index].strip()
    mutated["actions"][index] = _rewrite_amount(action, _CBR_RE, lambda amount: amount + 1)
    return mutated


def _mutate_action_dropped(data: dict[str, Any]) -> dict[str, Any] | None:
    for pattern in (_CALL_RE, _CBR_RE, _FOLD_RE):
        index = _first_action(data, pattern)
        if index is not None:
            mutated = copy.deepcopy(data)
            del mutated["actions"][index]
            return mutated
    return None


def _mutate_action_duplicated(data: dict[str, Any]) -> dict[str, Any] | None:
    """Repeat one raise; a repeated raise is illegal, so the chain must catch it.

    Hands without a raise are skipped: duplicating a check or a fold is not
    guaranteed to break consistency.
    """
    index = _first_action(data, _CBR_RE)
    if index is None:
        return None
    mutated = copy.deepcopy(data)
    mutated["actions"].insert(index + 1, mutated["actions"][index])
    return mutated


def _mutate_board_card_swapped(data: dict[str, Any]) -> dict[str, Any] | None:
    actions = data.get("actions")
    if not isinstance(actions, list):
        return None
    index = _first_action(data, _BOARD_RE)
    showdown = any(isinstance(a, str) and _SHOWDOWN_RE.match(a.strip()) for a in actions)
    if index is None or not showdown:
        return None
    used: set[str] = set()
    for action in actions:
        if isinstance(action, str):
            match = _DEAL_RE.match(action.strip())
            if match:
                cards = match.group("cards")
                used.update(cards[i : i + 2] for i in range(0, len(cards) - 1, 2))
    replacement = next((rank + suit for rank in _RANKS for suit in _SUITS if rank + suit not in used), None)
    if replacement is None:
        return None
    mutated = copy.deepcopy(data)
    action = mutated["actions"][index].strip()
    match = _BOARD_RE.match(action)
    if match is None:  # pragma: no cover - _first_action guaranteed the match
        return None
    cards = match.group("cards")
    swapped = replacement + cards[2:]
    mutated["actions"][index] = action[: match.start("cards")] + swapped + action[match.end("cards") :]
    return mutated


def _mutate_starting_stack_altered(data: dict[str, Any]) -> dict[str, Any] | None:
    """Bump one starting stack, only where that breaks consistency.

    On a winnings-declaring hand the bump leaves the document consistent -- net
    payoffs are invariant to the starting stack -- so the class does not apply and
    records ``skipped`` rather than counting a correct ``match`` as a missed
    detection. On a ``finishing_stacks`` hand it breaks chip conservation (the
    declared finals no longer follow from the starts and the play) and is caught.
    Only upward bumps are made; a downward bump would break stack coverage instead.
    """
    if not isinstance(data.get("finishing_stacks"), list):
        return None
    stacks = data.get("starting_stacks")
    if not isinstance(stacks, list) or not stacks:
        return None
    mutated = copy.deepcopy(data)
    mutated["starting_stacks"][0] = _bumped(stacks[0], Decimal(1))
    return mutated


def _mutate_finishing_stacks_altered(data: dict[str, Any]) -> dict[str, Any] | None:
    stacks = data.get("finishing_stacks")
    if not isinstance(stacks, list) or not stacks:
        return None
    mutated = copy.deepcopy(data)
    mutated["finishing_stacks"][0] = _bumped(stacks[0], Decimal(1))
    return mutated


def _blind_owner(player_count: int, index: int) -> int:
    """The 0-based player a blinds_or_straddles entry belongs to.

    Heads-up PHH assigns the first two entries in reverse (the big blind belongs
    to p1), mirroring the importer's own rule.
    """
    return 1 - index if player_count == 2 else index


def _mutate_blind_altered(data: dict[str, Any]) -> dict[str, Any] | None:
    """Bump a blind whose owner folds preflop without calling.

    Two measured consistency cases gate this class. A blind absorbed by a later
    call or raise total changes nothing, so only a blind that stands alone in the
    pot -- its owner folds preflop as their first action -- is targeted. And on a
    hand that declares no result (neither ``winnings`` nor ``finishing_stacks``)
    a standing blind bump only changes the derived pot, which both engines derive
    identically: consistent, so skipped. The bump breaks something only when a
    declaration can conflict with it.
    """
    if not isinstance(data.get("winnings"), list) and not isinstance(data.get("finishing_stacks"), list):
        return None
    blinds = data.get("blinds_or_straddles")
    stacks = data.get("starting_stacks")
    actions = data.get("actions")
    if not isinstance(blinds, list) or not isinstance(stacks, list) or not isinstance(actions, list):
        return None
    preflop = []
    for action in actions:
        if isinstance(action, str) and _DEAL_RE.match(action.strip()) and action.strip().startswith("d db"):
            break
        preflop.append(action)
    for index, value in enumerate(blinds):
        if _decimal(value) <= 0:
            continue
        owner = f"p{_blind_owner(len(stacks), index) + 1}"
        first = next((a.strip() for a in preflop if isinstance(a, str) and a.strip().startswith(f"{owner} ")), None)
        if first == f"{owner} f":
            mutated = copy.deepcopy(data)
            mutated["blinds_or_straddles"][index] = _bumped(value, Decimal(1))
            return mutated
    return None


def _mutate_noop(data: dict[str, Any]) -> dict[str, Any]:
    return data


def _mutate_consistent(data: dict[str, Any]) -> dict[str, Any]:
    """Scale every money field and action amount by two; the play is unchanged."""
    mutated = copy.deepcopy(data)
    for key in _MONEY_KEYS:
        values = mutated.get(key)
        if isinstance(values, list):
            mutated[key] = [_number(_decimal(value) * 2) if isinstance(value, (int, float)) else value for value in values]
    for key in _MONEY_SCALARS:
        value = mutated.get(key)
        if isinstance(value, (int, float)):
            mutated[key] = _number(_decimal(value) * 2)
    actions = mutated.get("actions")
    if isinstance(actions, list):
        scaled = []
        for action in actions:
            if isinstance(action, str):
                for pattern in (_CBR_RE, _PB_RE):
                    if pattern.match(action.strip()):
                        action = _rewrite_amount(action.strip(), pattern, lambda amount: amount * 2)
                        break
            scaled.append(action)
        mutated["actions"] = scaled
    return mutated


#: Each mutation receives its own deep copy of the parsed document and returns the
#: mutated document, or None when the class does not apply to the hand.
MUTATIONS: dict[str, Callable[[dict[str, Any]], dict[str, Any] | None]] = {
    "winnings-inflated": _mutate_winnings_inflated,
    "winnings-misattributed": _mutate_winnings_misattributed,
    "action-amount-altered": _mutate_action_amount_altered,
    "action-dropped": _mutate_action_dropped,
    "action-duplicated": _mutate_action_duplicated,
    "board-card-swapped": _mutate_board_card_swapped,
    "blind-altered": _mutate_blind_altered,
    "finishing-stacks-altered": _mutate_finishing_stacks_altered,
    "starting-stack-altered": _mutate_starting_stack_altered,
    "noop-rerender": _mutate_noop,
    "consistent-mutation": _mutate_consistent,
}


def probe_hand(text: str, classes: tuple[str, ...] = ALL_CLASSES) -> dict[str, Any]:
    """Probe one PHH hand text: the fidelity gate, then every requested class.

    Returns the per-hand record: the original outcome, the fidelity result, and per
    class the mutated outcome (``skipped`` when the class does not apply). Hands whose
    original outcome is not ``match`` record ``skipped: original-not-match``; hands
    whose re-render changes the outcome record ``skipped: renderer-unfaithful``.
    A malformed original (invalid TOML) is classified by the chain, never raised:
    it records ``skipped: original-not-match`` like any other non-match, so one
    bad file cannot abort the whole sample.
    """
    from fpdb_3_legacy import phh_export, pokerkit_diff

    original = pokerkit_diff.diff_hand(text)
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        # The chain above already classified the malformed original
        # (fpdb-refused or pokerkit-error), never match.
        data = None
    record: dict[str, Any] = {
        "variant": data.get("variant", "") if data is not None else "",
        "original": original["outcome"],
        "classes": {},
    }
    if original["outcome"] != "match" or data is None:
        record["skipped"] = "original-not-match"
        return record
    gate = pokerkit_diff.diff_hand(phh_export._render_document(data))  # noqa: SLF001
    if gate["outcome"] != original["outcome"] or gate.get("detail") != original.get("detail"):
        record["skipped"] = "renderer-unfaithful"
        return record
    record["fidelity"] = "faithful"
    for name in classes:
        mutated = MUTATIONS[name](copy.deepcopy(data))
        if mutated is None:
            record["classes"][name] = {"outcome": "skipped"}
            continue
        result = pokerkit_diff.diff_hand(phh_export._render_document(mutated))  # noqa: SLF001
        record["classes"][name] = {"outcome": result["outcome"], "detail": result["detail"]}
    return record


def _empty_bucket(name: str) -> dict[str, Any]:
    if name in INFORMATIONAL_CLASSES:
        return {"outcomes": {}}
    return {"caught": 0, "missed": [], "skipped": 0, "control-pass": 0, "control-fail": []}


def _tally(bucket: dict[str, Any], name: str, outcome: str, hand_id: str) -> None:
    """Add one class outcome of one hand to its summary bucket."""
    if name in INFORMATIONAL_CLASSES:
        counts = bucket["outcomes"]
        counts[outcome] = counts.get(outcome, 0) + 1
    elif outcome == "skipped":
        bucket["skipped"] += 1
    elif name in CONTROL_CLASSES:
        if outcome == "match":
            bucket["control-pass"] += 1
        else:
            bucket["control-fail"].append(hand_id)
    elif outcome in ("match", "fpdb-error"):  # a crash catches nothing
        bucket["missed"].append(hand_id)
    else:
        bucket["caught"] += 1


def summarize(records: list[dict[str, Any]], classes: tuple[str, ...]) -> dict[str, Any]:
    """The per-class summary: caught / missed / skipped, control-pass / control-fail,
    and plain outcome counts for informational classes."""
    per_class = {name: _empty_bucket(name) for name in classes}
    summary: dict[str, Any] = {"probed": 0, "skipped-original": 0, "renderer-unfaithful": 0}
    for record in records:
        skipped = record.get("skipped")
        if skipped == "original-not-match":
            summary["skipped-original"] += 1
            continue
        if skipped == "renderer-unfaithful":
            summary["renderer-unfaithful"] += 1
            continue
        summary["probed"] += 1
        for name, result in record["classes"].items():
            _tally(per_class[name], name, result["outcome"], record["id"])
    summary["classes"] = per_class
    return summary


def corpus_files(
    corpus_id: str,
    registry: Mapping[str, fetch.Corpus],
    repository: Path,
    cache: Path,
) -> list[tuple[str, Path]]:
    """The .phh files of a registry corpus or a plain directory, as (name, path), sorted."""
    if Path(corpus_id).is_dir():
        base = Path(corpus_id)
        return [(path.relative_to(base).as_posix(), path) for path in sorted(base.rglob("*.phh")) if path.is_file()]
    try:
        corpus = registry[corpus_id]
    except KeyError as exc:
        msg = f"Unknown corpus id {corpus_id!r}; use python -m tools.corpus.fetch --list"
        raise fetch.CorpusError(msg) from exc
    if corpus.format != "phh":
        raise fetch.CorpusError(f"{corpus_id}: the probe reads PHH hands, not format {corpus.format!r}")
    if corpus.downloadable:
        base = fetch.verify(corpus, cache)
        sources = [base]
    else:
        base = repository
        sources = [repository / url.removeprefix(fetch.REPOSITORY_PREFIX) for url in corpus.source_urls]
    found: dict[str, Path] = {}
    for source in sources:
        candidates = [source] if source.is_file() else source.rglob("*") if source.is_dir() else []
        for path in candidates:
            if path.is_file() and not path.is_symlink() and path.suffix.lower() == ".phh":
                found[path.relative_to(base).as_posix()] = path
    return sorted(found.items())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--corpus", default="phh-dataset-v4", help="a registry corpus id or a directory of .phh files")
    parser.add_argument("--limit", type=int, default=200, help="hands to probe, a seeded sample of the corpus files")
    parser.add_argument("--seed", type=int, default=20261219, help="the sample seed; a run is deterministic given it")
    parser.add_argument("--classes", default=",".join(ALL_CLASSES), help="comma-separated class filter")
    parser.add_argument("--output", type=Path, help="write the JSON report there")
    args = parser.parse_args(argv)

    from fpdb_3_legacy import pokerkit_diff

    if not pokerkit_diff.available():
        print("corruption probe: PokerKit is not installed; the probe needs the reference engine", file=sys.stderr)
        return 2
    classes = tuple(name for name in args.classes.split(",") if name)
    unknown = [name for name in classes if name not in ALL_CLASSES]
    if unknown:
        print(f"corruption probe: unknown classes: {', '.join(unknown)}", file=sys.stderr)
        return 2
    registry = fetch.load_registry()
    try:
        files = corpus_files(args.corpus, registry, fetch.ROOT, fetch.cache_root())
    except fetch.CorpusError as exc:
        print(f"corruption probe: {exc}", file=sys.stderr)
        return 2
    if not files:
        print(f"corruption probe: {args.corpus} selects no .phh file", file=sys.stderr)
        return 2
    rng = random.Random(args.seed)  # nosec B311 - seeded selection for reproducible reports, not security
    sample = sorted(rng.sample(files, args.limit)) if args.limit < len(files) else files
    records = []
    for index, (name, path) in enumerate(sample, start=1):
        record = {"id": f"{args.corpus}:{name}", **probe_hand(path.read_text(encoding="utf-8", errors="replace"), classes)}
        records.append(record)
        if index % 25 == 0:
            print(f"{index}/{len(sample)} probed", file=sys.stderr)
    summary = summarize(records, classes)
    report = {"corpus": args.corpus, "seed": args.seed, "limit": args.limit, "records": records, "summary": summary}
    if args.output:
        args.output.write_text(json.dumps(report, indent=1, default=str) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in summary.items() if key != "classes"}, default=str))
    for name, bucket in summary["classes"].items():
        print(f"  {name}: {json.dumps(bucket, default=str)}")
    failed = any(
        bucket.get("missed") or bucket.get("control-fail")
        for name, bucket in summary["classes"].items()
        if name not in INFORMATIONAL_CLASSES
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

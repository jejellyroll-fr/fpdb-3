"""Anonymize the repository-native Draw hand for Wave 9 certification."""

import re
from pathlib import Path


def anonymize_native_draw_fixture(source: Path, destination: Path) -> None:
    text = source.read_text(encoding="utf-8")
    names = list(dict.fromkeys(re.findall(r"(?m)^Seat \d+: (.*?) \(", text)))
    if len(names) < 5:
        raise ValueError("Unexpected native Draw fixture seats")
    aliases = {name: f"P{index}" for index, name in enumerate(names, 1)}
    for name in sorted(aliases, key=len, reverse=True):
        text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", aliases[name], text)
    text = re.sub(r"(PokerStars (?:Game|Hand) #)\d+", r"\g<1>990000000023", text)
    text = re.sub(r"(?m)^Table '[^']+'", "Table 'Synthetic W9'", text)
    destination.write_text(text, encoding="utf-8")

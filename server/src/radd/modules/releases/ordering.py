"""Newest-version-first order for release versions (RADD-1586).

A version is free text ("0.10.0", "v1.2", "BNX.2.3", "1.0.0-rc1"), so the database can only sort
it as text, which puts 0.10.0 between 0.1.0 and 0.2.0. It is read here as a series name, numbers
and a suffix. Versions that share a series sort together, newest first; the unnamed series
(plain numbers, with or without a leading "v") leads, and the others follow by name.
"""

import re
from collections.abc import Callable, Iterable

_VERSION = re.compile(r"^(?P<series>.*?)(?P<numbers>\d+(?:\.\d+)*)(?P<suffix>.*)$", re.DOTALL)
#: "-rc1", ".beta.2", "a1": before the version it leads to. Any other suffix comes after it.
_PRERELEASE = re.compile(r"^[-._ ]?(?:alpha|beta|preview|pre|rc|dev|snapshot|a|b)(?![a-z])", re.I)


def _natural(text: str) -> tuple[tuple[int, int, str], ...]:
    """Digits compare as numbers, everything else as lower-case text: rc10 is after rc9."""
    return tuple(
        (1, int(part), "") if part.isdecimal() else (0, 0, part)
        for part in re.split(r"(\d+)", text.lower())
        if part
    )


def _parts(version: str) -> tuple[str, tuple]:
    match = _VERSION.match(version.strip())
    if match is None:
        return version.strip().lower(), ()
    series = match["series"].lower()
    suffix = match["suffix"]
    stage = 1 if not suffix else 0 if _PRERELEASE.match(suffix) else 2
    numbers = tuple(int(number) for number in match["numbers"].split("."))
    return "" if series == "v" else series, (numbers, stage, _natural(suffix))


def newest_first[T](rows: Iterable[T], version: Callable[[T], str]) -> list[T]:
    """`rows` by version, newest first within each series. Python's sort is stable, so the
    second pass groups the series without disturbing the order inside one."""
    ordered = sorted(rows, key=lambda row: _parts(version(row))[1], reverse=True)
    return sorted(ordered, key=lambda row: _parts(version(row))[0])

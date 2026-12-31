"""Releases list newest version first (RADD-1586): a version is text, but it is not sorted as text."""

from radd.modules.releases.ordering import newest_first


def _sorted(*versions: str) -> list[str]:
    return newest_first(versions, lambda version: version)


def test_numbers_compare_as_numbers():
    assert _sorted("0.1.0", "0.10.0", "0.9.1", "1.0", "0.53.3") == [
        "1.0", "0.53.3", "0.10.0", "0.9.1", "0.1.0",
    ]  # fmt: skip


def test_a_prerelease_is_older_than_its_release_and_a_build_is_newer():
    assert _sorted("1.0.0-rc2", "1.0.0", "1.0.0-rc10", "v1.0.1", "1.0.0+build5") == [
        "v1.0.1", "1.0.0+build5", "1.0.0", "1.0.0-rc10", "1.0.0-rc2",
    ]  # fmt: skip


def test_a_named_series_stays_together_after_the_plain_versions():
    assert _sorted("site-0.1.9", "2.0", "BNX.2.3", "site-0.1.10", "Winter", "BNX.2.10") == [
        "2.0", "BNX.2.10", "BNX.2.3", "site-0.1.10", "site-0.1.9", "Winter",
    ]  # fmt: skip

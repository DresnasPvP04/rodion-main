import pytest

from app.cli.common import argument_text
from app.core.security import LoginThrottle, client_address
from app.core.text import storable


@pytest.mark.parametrize(
    ("peer", "forwarded", "expected"),
    [
        ("10.0.0.1", None, "10.0.0.1"),
        ("10.0.0.1", "", "10.0.0.1"),
        ("10.0.0.1", "203.0.113.7", "203.0.113.7"),
        # What the proxy observed comes last; the rest may be written by the caller.
        ("10.0.0.1", "1.2.3.4, 203.0.113.7", "203.0.113.7"),
        ("10.0.0.1", "203.0.113.7, ", "10.0.0.1"),
        (None, None, "?"),
        ("10.0.0.1", "x" * 500, "x" * 64),
    ],
)
def test_client_address(peer, forwarded, expected):
    assert client_address(peer, forwarded) == expected


def test_throttle_blocks_then_forgets(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("app.core.security.time.monotonic", lambda: now[0])
    throttle = LoginThrottle(window_seconds=60)
    for _ in range(3):
        assert not throttle.blocked({"a": 3})
        throttle.record_failure("a")
    assert throttle.blocked({"a": 3})
    now[0] += 61
    assert not throttle.blocked({"a": 3})
    assert throttle._failures == {}


def test_throttle_memory_is_bounded(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("app.core.security.time.monotonic", lambda: now[0])
    monkeypatch.setattr(LoginThrottle, "MAX_KEYS", 100)
    throttle = LoginThrottle(window_seconds=60)
    for i in range(150):  # never looked at again, as with one failure per invented address
        throttle.record_failure(f"old-{i}")
    now[0] += 61
    throttle.record_failure("new")
    assert set(throttle._failures) == {"new"}


def test_storable_removes_only_what_cannot_be_stored():
    assert storable("é\x00 😀\ud800 ع\n") == "é 😀 ع\n"
    assert storable({"a\x00": ["b\x00", 1, None, 2.5, {"c": ("d\udfff",)}]}) == {
        "a": ["b", 1, None, 2.5, {"c": ["d"]}]
    }
    untouched = {"a": ["b"]}
    assert storable(untouched) == untouched


@pytest.mark.parametrize(
    ("received", "meant"),
    [
        ("Code GÃ©nÃ©ral des ImpÃ´ts", "Code Général des Impôts"),  # make on Windows
        ("Code G\udce9n\udce9ral", "Code Général"),  # code page bytes, passed as they were
        ("Code Général des Impôts", "Code Général des Impôts"),
        ("Loi n° 0-00 de test, à l'œuvre — « ça »", "Loi n° 0-00 de test, à l'œuvre — « ça »"),
        ("Titre de test", "Titre de test"),
        ("عنوان تجريبي", "عنوان تجريبي"),
    ],
)
def test_a_title_damaged_by_the_terminal_is_read_as_it_was_typed(received, meant):
    assert argument_text(received) == meant

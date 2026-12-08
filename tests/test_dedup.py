from conftest import group_fixture

from lestrade.dedup import ACCEPTED, DUPLICATE, QUEUE_FULL, Dedup, dedup_key


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_key_is_route_status_and_sorted_fingerprints():
    g = group_fixture("mixed")
    assert dedup_key("oncall", g) == (
        "oncall|firing|f00d000000000001,f00d000000000002,f00d000000000003"
    )


def test_duplicate_within_ttl_and_expiry():
    clock = Clock()
    d = Dedup(300, clock)
    assert d.admit("k", lambda: True) == ACCEPTED
    clock.now += 299
    assert d.admit("k", lambda: True) == DUPLICATE
    clock.now += 2
    assert d.admit("k", lambda: True) == ACCEPTED


def test_expired_entries_are_pruned():
    clock = Clock()
    d = Dedup(10, clock)
    d.admit("a", lambda: True)
    d.admit("b", lambda: True)
    clock.now += 11
    assert len(d) == 0


def test_queue_full_does_not_record():
    d = Dedup(300, Clock())
    assert d.admit("k", lambda: False) == QUEUE_FULL
    assert "k" not in d
    assert d.admit("k", lambda: True) == ACCEPTED


def test_ttl_zero_disables():
    d = Dedup(0, Clock())
    assert d.admit("k", lambda: True) == ACCEPTED
    assert d.admit("k", lambda: True) == ACCEPTED
    assert len(d) == 0


def test_duplicate_does_not_enqueue():
    d = Dedup(300, Clock())
    d.admit("k", lambda: True)
    calls = []
    d.admit("k", lambda: calls.append(1) or True)
    assert calls == []

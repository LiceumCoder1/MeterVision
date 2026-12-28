from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
import pytest
from app.contracts.anomalies import Point, Policy, Event, AnalysisError


@pytest.fixture(scope="module")
def analyze():
    from generated.anomalies import analyze
    return analyze

START = datetime(2026, 4, 1, tzinfo=timezone.utc)
POLICY = Policy(D(50), 10, 20)


def series(values, times=(0, 10, 30)):
    return tuple(Point(i, START + timedelta(seconds=t), D(v))
                 for i, (v, t) in enumerate(zip(values, times), 1))


@pytest.mark.parametrize("values,times,expected", [
    ([], [], []), ([1], [0], []), ([1, 2], [0, 9], [(2, "interval")]),
    ([1, 2], [0, 21], [(2, "interval")]),
    ([1, 3, 6], [0, 10, 30], []), ([0, 0, 10], [0, 10, 20], []),
    (["1", "3", "6.0001"], [0, 10, 20], [(3, "growth")]),
    ([100, 102, 120], [0, 10, 31], [(3, "growth"), (3, "interval")]),
])
def test_events(analyze, values, times, expected):
    history = series(values, times)
    result = analyze(history=history, policy=POLICY)
    assert isinstance(result, tuple) and result == analyze(history, POLICY)
    assert [(e.reading_id, e.kind) for e in result] == expected
    for e in result:
        assert isinstance(e, Event) and 0 < len(e.message.strip()) <= 240
        assert "<" not in e.message and any("а" <= c <= "я" for c in e.message.lower())


@pytest.mark.parametrize("history,policy", [
    (series([1, 2], [0, 0]), POLICY), (series([2, 1]), POLICY),
    (series(["NaN"]), POLICY), ((), Policy(D(-1), 0, 10)),
    ((), Policy(D(1), 10, 9)), (series([-1]), POLICY),
    ((Point(1, START.replace(tzinfo=None), D(1)),), POLICY),
])
def test_invalid(analyze, history, policy):
    with pytest.raises(AnalysisError):
        analyze(history, policy)


def test_policy_change(analyze):
    assert analyze(series([1, 3, 7]), Policy(D(100), 0, 30)) == ()

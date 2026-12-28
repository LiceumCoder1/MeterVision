import pytest
from fastapi import HTTPException

from app.api.common import timestamp
from app.services.history import number, units


def test_exact_scales():
    for scale in range(15):
        for v in (0, 1, 999999999999999):
            assert units(number(v, scale), scale, 15) == v
    assert number(1230, 2) == "12.30"
    assert units("00012.30", 2, 7) == 1230


def test_utc():
    assert timestamp("2026-04-04T03:00:00+03:00") == timestamp("2026-04-04T00:00:00Z")
    for value in ["2026-01-02", "2026-01-02T00:00:00", "2026-01-02T00:00:00+01:62"]:
        with pytest.raises(HTTPException):
            timestamp(value)

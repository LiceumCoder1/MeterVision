import csv
from datetime import datetime, timezone
from decimal import Decimal
from io import BytesIO, StringIO
import pytest
from openpyxl import load_workbook
from app.contracts.export import MeterMeta, HistoryRow, ExportError


@pytest.fixture(scope="module")
def write_history():
    from generated.export import write_history
    return write_history

META = MeterMeta("0012", "water", "м³", 6, 2)
STAMP = datetime(2026, 4, 1, tzinfo=timezone.utc)
HEADER = ["Номер", "Тип", "Единица", "Дата UTC", "Исходное", "Значение", "Исправлено", "Расход"]


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
@pytest.mark.parametrize("raw", [None, "001230", '=1+2', 'а;"б"\nв'])
def test_report(write_history, fmt, raw):
    stream = BytesIO()
    rows = [] if raw is None else [
        HistoryRow(STAMP, raw, Decimal("12.31"), True, None),
        HistoryRow(STAMP, "001232", Decimal("12.32"), False, Decimal("0.01"))]
    assert write_history(meta=META, rows=iter(rows), format=fmt, target=stream) is None
    assert not stream.closed
    if fmt == "csv":
        assert stream.getvalue().startswith(b"\xef\xbb\xbf")
        data = list(csv.reader(StringIO(stream.getvalue().decode("utf-8-sig")), delimiter=";"))
    else:
        sheet = load_workbook(stream)["История"]
        assert all(cell.data_type != "f" for row in sheet for cell in row)
        data = [list(row) for row in sheet.values]
    assert data[0] == HEADER and len(data) == len(rows) + 1
    if rows:
        first = data[1]
        assert first[:4] == ["0012", "water", "м³", STAMP.isoformat()]
        assert first[4] == ("'" + raw if fmt == "csv" and raw.startswith("=") else raw)
        assert first[5] == ("12.31" if fmt == "csv" else 12.31)
        assert first[6] == "да" and first[7] in ("", None)
        assert data[2][6:] == ["нет", "0.01" if fmt == "csv" else 0.01]


def test_errors(write_history):
    with pytest.raises(ExportError):
        write_history(META, iter(()), "pdf", BytesIO())
    stream = BytesIO()
    stream.close()
    with pytest.raises(ExportError):
        write_history(META, iter(()), "csv", stream)

from io import BytesIO

import pytest
from openpyxl import Workbook

from core.errors import ProcessingError
from parsers.document_parser import parse_document


def _make_xlsx(sheets: dict[str, list[list[object]]]) -> bytes:
    workbook = Workbook()
    workbook.remove(workbook.active)
    for name, rows in sheets.items():
        worksheet = workbook.create_sheet(name)
        for row in rows:
            worksheet.append(row)
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def test_xlsx_single_sheet_converts_to_header_value_text() -> None:
    content = _make_xlsx({"数据": [["名称", "数量"], ["苹果", 3], ["香蕉", 5]]})
    parsed = parse_document(
        content=content, mime_type="application/octet-stream", filename="a.xlsx"
    )
    assert len(parsed.segments) == 1
    assert parsed.segments[0].section_path == ["数据"]
    text = parsed.segments[0].text
    assert "名称: 苹果" in text
    assert "数量: 3" in text
    assert "名称: 香蕉" in text


def test_xlsx_multiple_sheets_preserve_sheet_names() -> None:
    content = _make_xlsx({"表一": [["A"], [1]], "表二": [["B"], [2]]})
    parsed = parse_document(
        content=content, mime_type="application/octet-stream", filename="a.xlsx"
    )
    assert [segment.section_path for segment in parsed.segments] == [["表一"], ["表二"]]


def test_xlsx_with_only_header_fails_as_empty() -> None:
    content = _make_xlsx({"空表": [["列头"]]})
    with pytest.raises(ProcessingError, match="no usable text"):
        parse_document(content=content, mime_type="application/octet-stream", filename="a.xlsx")


def test_csv_converts_to_header_value_text() -> None:
    content = "名称,数量\n苹果,3\n香蕉,5\n".encode()
    parsed = parse_document(content=content, mime_type="text/csv", filename="a.csv")
    assert "名称: 苹果" in parsed.segments[0].text
    assert "数量: 5" in parsed.segments[0].text


def test_broken_xlsx_fails_clearly() -> None:
    with pytest.raises(ProcessingError, match="XLSX could not"):
        parse_document(
            content=b"not a real xlsx", mime_type="application/octet-stream", filename="a.xlsx"
        )

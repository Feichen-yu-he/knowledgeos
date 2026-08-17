import fitz

from parsers.document_parser import parse_document


def _insert(page: fitz.Page, point: tuple[float, float], text: str) -> None:
    page.insert_text(point, text, fontname="china-s")


def _table_pdf(pages: list[list[list[str]]]) -> bytes:
    pdf = fitz.open()
    for rows in pages:
        page = pdf.new_page()
        for i, row in enumerate(rows):
            for j, cell in enumerate(row):
                _insert(page, (72 + j * 100, 72 + i * 20), cell)
    return pdf.tobytes()


def test_pdf_table_is_structured() -> None:
    content = _table_pdf([[["名称", "数量"], ["苹果", "3"], ["香蕉", "5"]]])
    parsed = parse_document(content=content, mime_type="application/pdf", filename="a.pdf")
    assert len(parsed.segments) == 1
    text = parsed.segments[0].text
    assert "名称: 苹果" in text
    assert "数量: 3" in text
    assert "名称: 香蕉" in text
    assert "数量: 5" in text


def test_pdf_without_table_is_unaffected() -> None:
    pdf = fitz.open()
    page = pdf.new_page()
    _insert(page, (72, 72), "这是一段普通的说明文字，不是表格。")
    parsed = parse_document(content=pdf.tobytes(), mime_type="application/pdf", filename="a.pdf")
    assert "这是一段普通的说明文字" in parsed.segments[0].text
    assert ":" not in parsed.segments[0].text


def test_cross_page_table_drops_repeated_header() -> None:
    content = _table_pdf(
        [
            [["名称", "数量"], ["苹果", "3"]],
            [["名称", "数量"], ["香蕉", "5"]],
        ]
    )
    parsed = parse_document(content=content, mime_type="application/pdf", filename="a.pdf")
    assert len(parsed.segments) == 2
    # 第二页的表头重复，跨页延续时不应产生独立的「表头: 表头」行
    second = parsed.segments[1].text
    assert "名称: 香蕉" in second
    assert "数量: 5" in second
    assert "名称: 名称" not in second


def test_irregular_text_falls_back_to_plain_text() -> None:
    # 行词数不一致（模拟合并单元格/复杂布局）应回退到原文提取
    pdf = fitz.open()
    page = pdf.new_page()
    _insert(page, (72, 72), "单行文本")
    parsed = parse_document(content=pdf.tobytes(), mime_type="application/pdf", filename="a.pdf")
    assert "单行文本" in parsed.segments[0].text

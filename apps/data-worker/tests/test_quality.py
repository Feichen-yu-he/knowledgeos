from parsers.models import ParsedDocument, ParsedSegment
from processing.quality import score_quality


def _doc(
    text: str, *, title: str | None = None, section_path: list[str] | None = None
) -> ParsedDocument:
    return ParsedDocument(
        segments=[ParsedSegment(text, title, section_path or [], None)],
        title=title,
    )


def test_empty_document_scores_zero() -> None:
    assert score_quality(_doc("")) == 0.0
    assert score_quality(_doc("   \n\t ")) == 0.0


def test_garbage_document_scores_low() -> None:
    assert score_quality(_doc("�" * 1000)) < 0.3


def test_normal_document_scores_high() -> None:
    text = "企业知识问答平台提供文档检索服务，支持多租户隔离与权限控制。" * 200
    parsed = ParsedDocument(
        segments=[
            ParsedSegment(text, "产品说明", ["产品说明", "第一章"], None),
            ParsedSegment("补充内容。" * 100, "产品说明", ["产品说明", "第二章"], None),
        ],
        title="产品说明",
    )
    score = score_quality(parsed)
    assert 0.5 < score <= 0.9


def test_score_stays_within_unit_range() -> None:
    for text in ["", "短", "企业知识问答。" * 300, "�" * 500]:
        assert 0.0 <= score_quality(_doc(text)) <= 1.0

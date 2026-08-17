from parsers.models import ParsedDocument, ParsedSegment
from processing.chunking import clean_and_chunk


def test_small_segment_is_self_contained() -> None:
    doc = ParsedDocument([ParsedSegment("短文本", "标题", ["标题"])])
    chunks = clean_and_chunk(doc, target_size=700, overlap=120)
    assert len(chunks) == 1
    assert chunks[0].is_parent is False
    assert chunks[0].parent_ordinal is None


def test_large_segment_produces_parent_and_children() -> None:
    text = "甲" * 1500
    doc = ParsedDocument([ParsedSegment(text, "T", ["T"])])
    chunks = clean_and_chunk(doc, target_size=700, overlap=120)
    parents = [chunk for chunk in chunks if chunk.is_parent]
    children = [chunk for chunk in chunks if not chunk.is_parent]
    assert len(parents) == 1
    assert parents[0].content == text  # 父 chunk 内容完整
    assert parents[0].parent_ordinal is None
    assert len(children) >= 2
    for child in children:
        assert child.parent_ordinal == parents[0].ordinal


def test_no_orphan_children() -> None:
    doc = ParsedDocument(
        [
            ParsedSegment("乙" * 1500, "T", ["T"]),
            ParsedSegment("短文", None, []),
        ]
    )
    chunks = clean_and_chunk(doc, target_size=700, overlap=120)
    by_ordinal = {chunk.ordinal: chunk for chunk in chunks}
    for chunk in chunks:
        if chunk.parent_ordinal is not None:
            parent = by_ordinal[chunk.parent_ordinal]
            assert parent.is_parent is True


def test_children_are_ordered_after_parent() -> None:
    doc = ParsedDocument([ParsedSegment("丙" * 1500, "T", ["T"])])
    chunks = clean_and_chunk(doc, target_size=700, overlap=120)
    parent = next(chunk for chunk in chunks if chunk.is_parent)
    for child in (chunk for chunk in chunks if not chunk.is_parent):
        assert child.ordinal > parent.ordinal

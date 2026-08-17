from processing.simhash import (
    compute_simhash,
    decode_fingerprint,
    encode_fingerprint,
    hamming_distance,
)


def test_identical_text_has_zero_distance() -> None:
    text = "企业知识问答平台提供文档检索服务。错误码 ERR-1001 表示数据库连接失败。"
    assert hamming_distance(compute_simhash(text), compute_simhash(text)) == 0


def test_near_duplicate_has_small_distance() -> None:
    base = "企业知识问答平台提供文档检索服务，支持多租户隔离与权限控制。" * 30
    changed = base.replace("多租户隔离", "单租户隔离")  # 一处小改动
    distance = hamming_distance(compute_simhash(base), compute_simhash(changed))
    assert distance <= 8


def test_unrelated_texts_have_large_distance() -> None:
    left = "企业知识问答平台提供文档检索服务，支持多租户隔离与权限控制。" * 30
    right = "今天天气晴朗，适合去公园散步，公园里开满了各种鲜花和小草。" * 30
    assert hamming_distance(compute_simhash(left), compute_simhash(right)) > 20


def test_empty_text_has_zero_fingerprint() -> None:
    assert compute_simhash("") == 0
    assert compute_simhash("！！！") == 0


def test_fingerprint_roundtrip_is_16_char_hex() -> None:
    fingerprint = compute_simhash("some text content")
    encoded = encode_fingerprint(fingerprint)
    assert len(encoded) == 16
    assert decode_fingerprint(encoded) == fingerprint

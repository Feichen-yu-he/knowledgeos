"""64-bit SimHash fingerprinting for document-level near-duplicate detection.

SimHash is a locality-sensitive hash: two documents whose normalized token
streams are almost identical map to fingerprints with a small Hamming distance,
while unrelated documents are far apart.  Fingerprints are stored as 16-char
hex strings in ``documents.fingerprint`` and compared with a Hamming-distance
threshold (see :data:`DEFAULT_DEDUP_THRESHOLD`).
"""

from __future__ import annotations

import hashlib

from processing.tokenization import normalize_search_text

SIMHASH_BITS = 64
DEFAULT_DEDUP_THRESHOLD = 5


def compute_simhash(text: str) -> int:
    """Return the 64-bit SimHash for a document's normalized token stream."""
    tokens = normalize_search_text(text).split()
    if not tokens:
        return 0
    vector = [0] * SIMHASH_BITS
    for token in tokens:
        token_hash = _hash64(token)
        for bit in range(SIMHASH_BITS):
            vector[bit] += 1 if token_hash & (1 << bit) else -1
    fingerprint = 0
    for bit, weight in enumerate(vector):
        if weight > 0:
            fingerprint |= 1 << bit
    return fingerprint


def hamming_distance(left: int, right: int) -> int:
    """Count the differing bits between two fingerprints."""
    return (left ^ right).bit_count()


def encode_fingerprint(fingerprint: int) -> str:
    """Encode a fingerprint as the 16-char hex string persisted to the database."""
    return f"{fingerprint:016x}"


def decode_fingerprint(encoded: str) -> int:
    """Decode a stored hex fingerprint back to an integer."""
    return int(encoded, 16)


def _hash64(token: str) -> int:
    # md5 is stable across processes, unlike the built-in hash's random seed.
    return int.from_bytes(hashlib.md5(token.encode("utf-8")).digest()[:8], "big")

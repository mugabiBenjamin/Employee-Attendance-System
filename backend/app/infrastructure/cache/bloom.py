"""In-memory multi-hash Bloom filter implementing ``app.domain.ports.BloomFilterPort``."""

from __future__ import annotations

import hashlib
import math


class InMemoryBloomFilter:
    """Space-efficient probabilistic membership filter using Kirsch-Mitzenmacher double hashing.

    Guarantees zero false negatives (if ``might_contain(item)`` is ``False``, ``item`` was
    definitely never added) with a configurable false-positive rate ``error_rate``.
    """

    def __init__(self, *, capacity: int = 10_000, error_rate: float = 0.01) -> None:
        if capacity < 1:
            raise ValueError("capacity must be >= 1")
        if not (0.0 < error_rate < 1.0):
            raise ValueError("error_rate must be strictly between 0 and 1")

        self._capacity = capacity
        self._error_rate = error_rate
        # Optimal bit array length m = -(n * ln(p)) / (ln(2)^2)
        bit_count = max(64, math.ceil(-(capacity * math.log(error_rate)) / (math.log(2) ** 2)))
        # Optimal hash count k = (m / n) * ln(2)
        hash_count = max(1, round((bit_count / capacity) * math.log(2)))

        self._bit_count = bit_count
        self._hash_count = hash_count
        self._bits = bytearray((bit_count + 7) // 8)
        self._count = 0

    @property
    def bit_count(self) -> int:
        return self._bit_count

    @property
    def hash_count(self) -> int:
        return self._hash_count

    @property
    def item_count(self) -> int:
        return self._count

    def _hashes(self, item: str) -> tuple[int, int]:
        digest = hashlib.blake2b(item.encode("utf-8"), digest_size=16).digest()
        h1 = int.from_bytes(digest[:8], "big")
        h2 = int.from_bytes(digest[8:], "big") | 1  # Ensure odd step for full-cycle probing
        return h1, h2

    def add(self, item: str) -> None:
        h1, h2 = self._hashes(item)
        m = self._bit_count
        for i in range(self._hash_count):
            pos = (h1 + i * h2) % m
            self._bits[pos >> 3] |= 1 << (pos & 7)
        self._count += 1

    def might_contain(self, item: str) -> bool:
        h1, h2 = self._hashes(item)
        m = self._bit_count
        for i in range(self._hash_count):
            pos = (h1 + i * h2) % m
            if not (self._bits[pos >> 3] & (1 << (pos & 7))):
                return False
        return True

    def clear(self) -> None:
        self._bits = bytearray((self._bit_count + 7) // 8)
        self._count = 0

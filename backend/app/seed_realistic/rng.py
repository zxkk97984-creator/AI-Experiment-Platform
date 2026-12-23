# -*- coding: utf-8 -*-
"""确定性随机源：按 (seed, namespace, *keys) 派生独立随机序列。

同一随机种子与语义 key 永远得到相同序列；不同模块/实体互不干扰，
新增一门课程不会改变既有学生的历史随机结果。
"""
from __future__ import annotations

import hashlib
import random
from typing import Iterable, Sequence, TypeVar

T = TypeVar("T")


class RealisticRNG:
    """薄封装：内部使用 SHA-256 派生种子，不依赖 Python hash 随机化。"""

    __slots__ = ("seed", "_rng")

    def __init__(self, seed: int, *parts: object):
        key = ":".join(str(p) for p in parts)
        digest = hashlib.sha256(f"{seed}:{key}".encode("utf-8")).digest()
        self.seed = seed
        self._rng = random.Random(int.from_bytes(digest[:16], "big"))

    def rng(self) -> random.Random:
        return self._rng

    def random(self) -> float:
        return self._rng.random()

    def uniform(self, a: float, b: float) -> float:
        return self._rng.uniform(a, b)

    def randint(self, a: int, b: int) -> int:
        if a > b:
            a, b = b, a
        return self._rng.randint(a, b)

    def choice(self, seq: Sequence[T]) -> T:
        return self._rng.choice(seq)

    def choices(self, seq: Sequence[T], k: int) -> list[T]:
        return self._rng.choices(seq, k=k)

    def sample(self, seq: Sequence[T], k: int) -> list[T]:
        return self._rng.sample(list(seq), k)

    def shuffle(self, seq: list) -> None:
        self._rng.shuffle(seq)

    def chance(self, p: float) -> bool:
        return self._rng.random() < p

    def gauss(self, mu: float, sigma: float) -> float:
        return self._rng.gauss(mu, sigma)

    def weighted(self, pairs: Sequence[tuple[T, float]]) -> T:
        total = sum(w for _, w in pairs)
        roll = self._rng.random() * total
        acc = 0.0
        for value, weight in pairs:
            acc += weight
            if roll <= acc:
                return value
        return pairs[-1][0]

    def sub(self, *parts: object) -> "RealisticRNG":
        return RealisticRNG(self.seed, *parts)

    def byte_hex(self, n: int = 12) -> str:
        return "".join(self._rng.choice("0123456789abcdef") for _ in range(n * 2))[: n * 2]


def make_rng(seed: int, *parts: object) -> RealisticRNG:
    return RealisticRNG(seed, *parts)


def weighted_choice(rng: RealisticRNG, pairs: Sequence[tuple[T, float]]) -> T:
    return rng.weighted(pairs)


def split_buckets(rng: RealisticRNG, items: Iterable[T], weights: Sequence[float]) -> list[tuple[T, float]]:
    values = list(items)
    return list(zip(values, weights[: len(values)]))

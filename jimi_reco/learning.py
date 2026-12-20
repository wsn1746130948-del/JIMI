"""Small online binary ranker. Learns from explicit, attributed reactions only.

Each account owns one bounded FTRL-Proximal model. Feature IDs are derived from
finite, approved categories; no user strings are inputs to this model.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from hashlib import blake2s

from .policy import decay


def fingerprint(value: str) -> str:
    return blake2s(value.encode("utf-8", errors="surrogatepass"), digest_size=12).hexdigest()


@dataclass(frozen=True, slots=True)
class Context:
    slot: str
    last_app: str = ""
    last_topic: str = ""


def features(surface: str, family: str, topic: str, intent: str, ctx: Context):
    # Learn global preferences, personal time-of-day patterns, and transitions.
    # No continuous record of the user's app journey is necessary.
    common = (f"category/{family}", f"surface/{surface}/{family}", f"intent/{surface}/{intent}",
              f"slot/{ctx.slot}/{family}", f"task/{family}/{intent}", f"topic/{topic}")
    transient = []
    if ctx.last_app:
        transient.extend((f"after/{ctx.last_app}/{family}", f"next/{ctx.last_app}/{intent}"))
    if ctx.last_topic:
        transient.append(f"from/{ctx.last_topic}/{family}")
    return tuple(fingerprint(x) for x in common), tuple(fingerprint(x) for x in transient)


@dataclass(slots=True)
class Cell:
    z: float
    n: float
    updated: int


class OnlineRanker:
    """A bounded sparse model with analytical decay and an uncertainty bonus."""
    alpha = .38
    beta = 1.0
    l1 = .045
    l2 = .45

    def __init__(self, policy):
        self.policy = policy
        self.weights: dict[str, Cell] = {}
        self.ephemeral: set[str] = set()

    def _read(self, key, now):
        row = self.weights.get(key)
        if row is None:
            return 0., 0., 0.
        attenuation = decay(1., now - row.updated, self.policy.model_half)
        z = row.z * attenuation
        n = row.n * attenuation**2
        if abs(z) <= self.l1:
            return z, n, 0.
        w = -(z - math.copysign(self.l1, z)) / ((self.beta + math.sqrt(n)) / self.alpha + self.l2)
        return z, n, w

    def predict(self, pair, now):
        stable, transient = pair
        mass = 0.
        score = 0.
        for key in (*stable, *transient):
            _, n, w = self._read(key, now)
            score += w
            mass += n
        # A model output is evidence for ordering, not a calibrated probability
        # that a user will buy, play, or click anything.
        p = 1 / (1 + math.exp(-max(-12., min(12., score))))
        return p, (1 + mass) ** -.5

    def learn(self, pair, positive: bool, now):
        # 根据“预测与明确选择的差”更新权重。这里没有隐式负样本，用户没点过
        # 的推荐只在排序时冷却。临时上下文的特征标记到 ephemeral，写缓存时跳过。
        p, _ = self.predict(pair, now)
        gradient = p - float(positive)
        squared = gradient * gradient
        stable, transient = pair
        self.ephemeral.update(transient)
        for key in (*stable, *transient):
            z, n, w = self._read(key, now)
            sigma = (math.sqrt(n + squared) - math.sqrt(n)) / self.alpha
            self.weights[key] = Cell(z + gradient - sigma * w, n + squared, now)
        if len(self.weights) > self.policy.model_limit:
            victims = sorted(self.weights, key=lambda k: (self.weights[k].updated, self.weights[k].n))
            for key in victims[:len(self.weights) - self.policy.model_limit]:
                self.weights.pop(key)
                self.ephemeral.discard(key)

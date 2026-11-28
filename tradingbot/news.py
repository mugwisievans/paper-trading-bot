"""News seam and headline sentiment.

Sentiment is a fixed lexicon score (VADER plus finance terms), not a learned
model. Recent headlines weigh more (half-life ~2 days).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Protocol

FINANCE_TERMS = {
    "beat": 1.5, "beats": 1.5, "upgrade": 2.0, "upgraded": 2.0, "upgrades": 2.0, "outperform": 1.5,
    "surge": 2.0, "surges": 2.0, "soar": 2.0, "soars": 2.0, "rally": 1.5, "rallies": 1.5,
    "record": 1.0, "bullish": 2.0, "buyback": 1.0, "approval": 1.5, "approved": 1.5,
    "miss": -1.5, "misses": -1.5, "downgrade": -2.0, "downgraded": -2.0, "downgrades": -2.0,
    "underperform": -1.5, "plunge": -2.5, "plunges": -2.5, "tumble": -2.0, "tumbles": -2.0,
    "slump": -2.0, "slumps": -2.0, "selloff": -2.0, "sell-off": -2.0, "bearish": -2.0,
    "lawsuit": -1.5, "probe": -1.5, "investigation": -1.5, "recall": -1.5, "fraud": -3.0,
    "bankruptcy": -3.0, "layoffs": -1.5, "resigns": -1.5, "hack": -2.5, "hacked": -2.5,
    "tariff": -1.0, "tariffs": -1.0, "warning": -1.5, "cuts": -1.0, "crash": -3.0,
}


@dataclass
class Headline:
    title: str
    summary: str
    published: datetime
    source: str
    url: str
    sentiment: float = 0.0


@dataclass
class NewsSummary:
    symbol: str
    score: float | None  # weighted mean compound sentiment in [-1, 1]; None if no headlines
    headlines: list[Headline] = field(default_factory=list)


class NewsSource(Protocol):
    def headlines(self, symbol: str) -> list[Headline]: ...


class YahooNews:
    def headlines(self, symbol: str) -> list[Headline]:
        import yfinance as yf

        out = []
        for item in yf.Ticker(symbol).news or []:
            c = item.get("content", item)
            title = c.get("title") or ""
            if not title:
                continue
            try:
                published = datetime.fromisoformat(c.get("pubDate", "").replace("Z", "+00:00"))
            except ValueError:
                published = datetime.now(timezone.utc)
            out.append(Headline(
                title=title,
                summary=c.get("summary") or "",
                published=published,
                source=(c.get("provider") or {}).get("displayName", ""),
                url=(c.get("canonicalUrl") or c.get("clickThroughUrl") or {}).get("url", ""),
            ))
        return out


class SentimentScorer:
    def __init__(self):
        from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

        self._vader = SentimentIntensityAnalyzer()
        self._vader.lexicon.update(FINANCE_TERMS)

    def score_text(self, text: str) -> float:
        return self._vader.polarity_scores(text)["compound"]

    def summarise(self, symbol: str, headlines: list[Headline], now: datetime | None = None,
                  half_life_days: float = 2.0, max_age_days: float = 7.0) -> NewsSummary:
        now = now or datetime.now(timezone.utc)
        num = den = 0.0
        kept = []
        for h in headlines:
            age = (now - h.published).total_seconds() / 86400
            if age > max_age_days:
                continue
            h.sentiment = self.score_text(f"{h.title}. {h.summary}")
            w = 0.5 ** (max(age, 0) / half_life_days)
            num += w * h.sentiment
            den += w
            kept.append(h)
        kept.sort(key=lambda h: h.published, reverse=True)
        return NewsSummary(symbol, (num / den) if den else None, kept)


def gather_news(symbols: list[str], source: NewsSource, scorer: SentimentScorer) -> dict[str, NewsSummary]:
    out = {}
    for s in symbols:
        try:
            out[s] = scorer.summarise(s, source.headlines(s))
        except Exception as exc:  # network hiccup on one symbol shouldn't stop the run
            out[s] = NewsSummary(s, None)
            print(f"  news unavailable for {s}: {exc}")
    return out


def describe(score: float | None) -> str:
    if score is None or (isinstance(score, float) and math.isnan(score)):
        return "no news"
    if score >= 0.3:
        return "positive"
    if score >= 0.05:
        return "slightly positive"
    if score > -0.05:
        return "neutral"
    if score > -0.3:
        return "slightly negative"
    return "negative"

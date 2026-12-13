import json
import logging
import re
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field, ValidationError

GROQ_CHAT_COMPLETIONS_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODEL_ID = "openai/gpt-oss-120b"

_DEFAULT_LOGGER = logging.getLogger("stockpulse.news_analyzer")

_NEGATIVE_DIP_CATALYSTS: tuple[tuple[str, float], ...] = (
    ("sec probe", 0.35),
    ("investigation", 0.28),
    ("antitrust", 0.25),
    ("lawsuit", 0.22),
    ("recall", 0.30),
    ("guidance cut", 0.35),
    ("cuts guidance", 0.35),
    ("cut guidance", 0.35),
    ("downgrade", 0.26),
    ("downgraded", 0.26),
    ("miss", 0.22),
    ("missed", 0.22),
    ("slump", 0.25),
    ("plunge", 0.28),
    ("drop", 0.18),
    ("decline", 0.18),
    ("warning", 0.24),
    ("warned", 0.24),
    ("margin pressure", 0.24),
    ("tariff", 0.20),
    ("ban", 0.26),
    ("layoff", 0.18),
    ("delay", 0.18),
    ("supply chain", 0.16),
    ("default", 0.35),
    ("loss", 0.18),
)

_POSITIVE_CATALYSTS: tuple[tuple[str, float], ...] = (
    ("beat", 0.22),
    ("beats", 0.22),
    ("upgrade", 0.24),
    ("upgraded", 0.24),
    ("record", 0.18),
    ("surge", 0.22),
    ("raises guidance", 0.28),
    ("raised guidance", 0.28),
    ("partnership", 0.15),
    ("expansion", 0.15),
    ("approved", 0.20),
    ("strong demand", 0.20),
)


class NewsRiskAnalysis(BaseModel):
    """Structured dip-risk assessment for a breaking stock news headline."""

    sentiment: Literal["positive", "neutral", "negative"]
    dip_risk_score: float = Field(..., ge=0.0, le=1.0)
    predicted_direction: Literal["up", "flat", "down"]
    reason: str = Field(..., min_length=1, max_length=240)


def _strip_json_fences(raw_text: str) -> str:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def fallback_score_headline(
    ticker: str,
    headline: str,
    earnings_context: dict[str, Any] | None = None,
) -> NewsRiskAnalysis:
    """Compute a deterministic dip-risk score when Groq API is unavailable."""
    lowered = headline.lower()
    neg_hits = [phrase for phrase, _ in _NEGATIVE_DIP_CATALYSTS if phrase in lowered]
    pos_hits = [phrase for phrase, _ in _POSITIVE_CATALYSTS if phrase in lowered]

    score = 0.25
    score += sum(weight for phrase, weight in _NEGATIVE_DIP_CATALYSTS if phrase in lowered)
    score -= sum(weight for phrase, weight in _POSITIVE_CATALYSTS if phrase in lowered)

    margin_note = ""
    if earnings_context:
        margin = earnings_context.get("margin_pct")
        prev_margin = earnings_context.get("prev_margin_pct")
        if (
            isinstance(margin, (int, float))
            and isinstance(prev_margin, (int, float))
            and margin < prev_margin
        ):
            score += 0.10
            margin_note = " alongside compressing margins"

    clamped = round(max(0.05, min(0.95, score)), 2)

    if clamped >= 0.60 or (len(neg_hits) > len(pos_hits) and clamped >= 0.45):
        sentiment: Literal["positive", "neutral", "negative"] = "negative"
        direction: Literal["up", "flat", "down"] = "down"
        drivers = ", ".join(neg_hits[:3]) if neg_hits else "bearish headline signals"
        reason = f"Fallback risk model flagged {ticker} dip drivers ({drivers}){margin_note}."
    elif pos_hits and not neg_hits:
        sentiment = "positive"
        direction = "up"
        reason = f"Fallback risk model saw supportive catalyst ({', '.join(pos_hits[:2])})."
    else:
        sentiment = "neutral"
        direction = "flat"
        reason = f"Fallback risk model found no strong near-term dip catalyst for {ticker}."

    return NewsRiskAnalysis(
        sentiment=sentiment,
        dip_risk_score=clamped,
        predicted_direction=direction,
        reason=reason[:240],
    )


def _build_groq_payload(
    ticker: str,
    headline: str,
    earnings_context: dict[str, Any] | None,
    quote_context: dict[str, Any] | None,
) -> dict[str, Any]:
    context_parts = [f"Ticker: {ticker}", f"Headline: {headline}"]
    if quote_context:
        context_parts.append(
            f"Current Quote: price=${quote_context.get('price')}, "
            f"change_pct={quote_context.get('change_pct')}%, "
            f"volume={quote_context.get('volume')}"
        )
    if earnings_context:
        context_parts.append(
            f"Latest Earnings ({earnings_context.get('quarter', 'N/A')}): "
            f"revenue={earnings_context.get('revenue')} vs prev={earnings_context.get('prev_revenue')}, "
            f"net_profit={earnings_context.get('net_profit')} vs prev={earnings_context.get('prev_net_profit')}, "
            f"margin_pct={earnings_context.get('margin_pct')}% vs prev={earnings_context.get('prev_margin_pct')}%"
        )

    schema = {
        "type": "object",
        "properties": {
            "sentiment": {
                "type": "string",
                "enum": ["positive", "neutral", "negative"],
            },
            "dip_risk_score": {
                "type": "number",
                "minimum": 0.0,
                "maximum": 1.0,
            },
            "predicted_direction": {
                "type": "string",
                "enum": ["up", "flat", "down"],
            },
            "reason": {"type": "string"},
        },
        "required": ["sentiment", "dip_risk_score", "predicted_direction", "reason"],
        "additionalProperties": False,
    }

    return {
        "model": GROQ_MODEL_ID,
        "temperature": 0.1,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are a quantitative equity news risk analyst. "
                    "Given a breaking headline and optional earnings/quote context, estimate near-term "
                    "downside dip risk (dip_risk_score from 0.0 = minimal dip risk to 1.0 = severe imminent dip risk). "
                    "Return JSON only matching the requested schema, with a concise reason under 200 characters."
                ),
            },
            {
                "role": "user",
                "content": "\n".join(context_parts),
            },
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "news_dip_risk_analysis",
                "strict": False,
                "schema": schema,
            },
        },
    }


async def analyze_news_dip_risk(
    ticker: str,
    headline: str,
    groq_api_key: str = "",
    earnings_context: dict[str, Any] | None = None,
    quote_context: dict[str, Any] | None = None,
    timeout_seconds: float = 12.0,
    logger: logging.Logger | None = None,
) -> tuple[NewsRiskAnalysis, Literal["groq", "fallback"]]:
    """Analyze breaking news using Groq openai/gpt-oss-120b with deterministic fallback."""
    log = logger or _DEFAULT_LOGGER
    normalized_ticker = ticker.strip().upper()
    cleaned_key = groq_api_key.strip()

    if not cleaned_key:
        return (
            fallback_score_headline(normalized_ticker, headline, earnings_context),
            "fallback",
        )

    payload = _build_groq_payload(normalized_ticker, headline, earnings_context, quote_context)
    headers = {
        "Authorization": f"Bearer {cleaned_key}",
        "Content-Type": "application/json",
    }

    try:
        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            response = await client.post(GROQ_CHAT_COMPLETIONS_URL, json=payload, headers=headers)
            response.raise_for_status()
            body = response.json()

        choices = body.get("choices") or []
        if not choices:
            raise ValueError("Groq response contained no choices")
        content = choices[0].get("message", {}).get("content", "")
        if not isinstance(content, str) or not content.strip():
            raise ValueError("Groq response message content was empty")

        parsed = NewsRiskAnalysis.model_validate_json(_strip_json_fences(content))
        return (
            parsed.model_copy(update={"dip_risk_score": round(parsed.dip_risk_score, 2)}),
            "groq",
        )
    except (
        httpx.HTTPError,
        json.JSONDecodeError,
        ValidationError,
        KeyError,
        TypeError,
        ValueError,
    ) as exc:
        log.warning(
            "Groq news dip-risk scoring failed for %s (%s); using fallback scorer",
            normalized_ticker,
            exc,
        )
        return (
            fallback_score_headline(normalized_ticker, headline, earnings_context),
            "fallback",
        )

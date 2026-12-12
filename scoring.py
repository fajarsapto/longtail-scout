"""Transparent, rule-based scoring for LongTail Scout.

Every rule below is LongTail Scout's own logic — the scores and BUY / WATCH /
AVOID labels are computed locally from CoinGecko numbers and are NOT
CoinGecko fields. The rules and thresholds are public so a judge can check
each score against the cited data.

Signals:
  score >= 70            -> BUY   (paper signal only, never a real trade)
  45 <= score < 70       -> WATCH
  score < 45             -> AVOID
  any hard red flag      -> AVOID regardless of score
"""

from __future__ import annotations

import math
from datetime import datetime, timezone

import config


def _clamp(value, low=0.0, high=100.0):
    return max(low, min(high, value))


def _scale(value, full_at, zero_at=0.0):
    """Linear 0..100 scale: 0 at zero_at, 100 at full_at (and above)."""
    if value is None:
        return None
    if value <= zero_at:
        return 0.0
    if value >= full_at:
        return 100.0
    return 100.0 * (value - zero_at) / (full_at - zero_at)


def _pool_age_days(pool_created_at):
    if not pool_created_at:
        return None
    try:
        created = datetime.fromisoformat(
            pool_created_at.replace("Z", "+00:00"))
        return (datetime.now(timezone.utc) - created).total_seconds() / 86400
    except ValueError:
        return None


def score_onchain(pool, info, market, ohlcv, holders):
    """Score one Solana pool/token from onchain data. Returns a result dict."""
    reasons, red_flags = [], []
    parts = {}

    liq = pool.get("liquidity_usd") or market.get("total_reserve_usd")
    parts["liquidity"] = _scale(liq, config.SCORE_LIQ_FULL)
    if parts["liquidity"] is None:
        reasons.append("Liquidity not reported by the API.")
    elif liq < config.SCORE_LIQ_MIN:
        red_flags.append(
            f"Liquidity is only ${liq:,.0f} (below ${config.SCORE_LIQ_MIN:,.0f}).")
    else:
        reasons.append(f"Liquidity ${liq:,.0f}.")

    vol = pool.get("volume_24h_usd") or market.get("volume_24h_usd")
    parts["volume_24h"] = _scale(vol, config.SCORE_VOL_FULL)
    if parts["volume_24h"] is None:
        reasons.append("24h volume not reported by the API.")
    else:
        reasons.append(f"24h volume ${vol:,.0f}.")

    change = pool.get("price_change_24h_pct") or market.get("price_change_24h_pct")
    if change is None:
        parts["momentum"] = None
        reasons.append("24h price change not reported by the API.")
    else:
        if abs(change) > config.EXTREME_MOVE_PCT:
            red_flags.append(
                f"Extreme 24h move of {change:+.1f}% — parabolic / crash risk.")
            parts["momentum"] = 0.0
        elif change < -50:
            parts["momentum"] = 20.0
            reasons.append(f"Down {abs(change):.1f}% in 24h.")
        elif change > 150:
            parts["momentum"] = 40.0
            reasons.append(f"Up {change:.1f}% in 24h — hot, chasing risk.")
        else:
            parts["momentum"] = _clamp(50 + change)
            reasons.append(f"24h change {change:+.1f}%.")

    age = _pool_age_days(pool.get("pool_created_at"))
    parts["pool_age"] = _scale(age, config.SCORE_AGE_FULL_DAYS) if age is not None else None
    if age is None:
        reasons.append("Pool creation date not reported by the API.")
    else:
        reasons.append(f"Pool age {age:.1f} days.")

    gt = info.get("gt_score")
    parts["gt_score"] = gt if gt is not None else None
    if gt is None:
        reasons.append("GT Score not reported by the API.")
    else:
        reasons.append(f"CoinGecko GT Score {gt:.0f}/100.")

    mint = info.get("mint_authority")
    freeze = info.get("freeze_authority")
    mint_reported = info.get("mint_authority_reported")
    freeze_reported = info.get("freeze_authority_reported")
    safety = 100.0
    if not mint_reported and not freeze_reported:
        safety = None
        reasons.append("Mint/freeze authority not reported by the API.")
    else:
        if mint_reported:
            if mint:
                red_flags.append("Mint authority is still live (supply can inflate).")
                safety -= 60
            else:
                reasons.append("Mint authority renounced.")
        if freeze_reported:
            if freeze:
                red_flags.append("Freeze authority is still live (holders can be frozen).")
                safety -= 40
            else:
                reasons.append("Freeze authority disabled.")
    parts["safety"] = None if safety is None else max(0.0, safety)

    holders_count = info.get("holders_count")
    parts["holders"] = (_scale(holders_count, config.SCORE_HOLDERS_FULL)
                        if holders_count is not None else None)
    if holders_count is not None:
        reasons.append(f"{holders_count:,} holders.")
    top10 = None
    if holders and holders.get("holders"):
        shares = [h["share_pct"] for h in holders["holders"]
                  if h.get("share_pct") is not None]
        if shares:
            top10 = sum(sorted(shares, reverse=True)[:10])
            reasons.append(f"Top 10 holders own {top10:.1f}% of supply.")
            if top10 > 50:
                red_flags.append(
                    f"Top 10 holders own {top10:.1f}% — concentrated supply.")

    # Weights: safety and liquidity matter most for long-tail tokens; pool
    # age and holder count are weaker signals.
    weights = {"liquidity": 1.5, "volume_24h": 1.0, "momentum": 1.5,
               "pool_age": 0.5, "gt_score": 1.0, "safety": 1.5,
               "holders": 0.5}
    scored = [(v, weights[k]) for k, v in parts.items() if v is not None]
    if scored:
        score = round(sum(v * w for v, w in scored)
                      / sum(w for _, w in scored), 1)
    else:
        score = 0.0
    return _verdict(score, red_flags, reasons, parts)


def _band_mcap(mcap):
    """Market-cap score for long-tail hunting: the sweet spot is $10M-$100M.

    Below $1M is too thin to trust, $10M-$100M scores full, and above that
    the token is less and less "long tail" (50 at $500M+).
    """
    if mcap is None:
        return None
    if mcap < 1_000_000:
        return 0.0
    if mcap < 10_000_000:
        return 100.0 * (mcap - 1_000_000) / 9_000_000
    if mcap <= 100_000_000:
        return 100.0
    if mcap >= 500_000_000:
        return 50.0
    return 100.0 - 50.0 * (mcap - 100_000_000) / 400_000_000


def score_demo(coin, chart):
    """Score one Solana-ecosystem coin from public market data."""
    reasons, red_flags = [], []
    parts = {}

    mcap = coin.get("market_cap_usd")
    parts["market_cap"] = _band_mcap(mcap)
    if mcap is None:
        reasons.append("Market cap not reported by the API.")
    else:
        reasons.append(f"Market cap ${mcap:,.0f}.")

    vol = coin.get("volume_24h_usd")
    ratio = (vol / mcap) if (vol is not None and mcap) else None
    parts["volume_ratio"] = _scale(ratio, config.SCORE_VOL_MCAP_FULL) if ratio is not None else None
    if ratio is None:
        reasons.append("24h volume not reported by the API.")
    else:
        reasons.append(f"24h volume ${vol:,.0f} ({ratio:.1%} of market cap).")

    change = coin.get("price_change_24h_pct")
    if change is None:
        parts["momentum"] = None
        reasons.append("24h price change not reported by the API.")
    else:
        if abs(change) > config.EXTREME_MOVE_PCT:
            red_flags.append(
                f"Extreme 24h move of {change:+.1f}% — parabolic / crash risk.")
            parts["momentum"] = 0.0
        elif change < -50:
            parts["momentum"] = 20.0
            reasons.append(f"Down {abs(change):.1f}% in 24h.")
        else:
            parts["momentum"] = _clamp(50 + change)
            reasons.append(f"24h change {change:+.1f}%.")

    prices = [p for _, p in (chart.get("prices") or []) if p]
    if len(prices) >= 2:
        mean = sum(prices) / len(prices)
        variance = sum((p - mean) ** 2 for p in prices) / len(prices)
        vol_pct = 100 * math.sqrt(variance) / mean if mean else None
        trend_pct = 100 * (prices[-1] - prices[0]) / prices[0] if prices[0] else None
        parts["stability"] = _clamp(100 - (vol_pct or 0) * 10) if vol_pct is not None else None
        reasons.append(
            f"24h range ${min(prices):,.4f}–${max(prices):,.4f} "
            f"(volatility {vol_pct:.1f}%, trend {trend_pct:+.1f}%).")
    else:
        parts["stability"] = None
        reasons.append("24h price history not reported by the API.")

    ath_change = coin.get("ath_change_pct")
    if ath_change is not None:
        parts["ath_distance"] = _clamp(100 + ath_change)
        reasons.append(f"{abs(ath_change):.1f}% below all-time high.")
    else:
        parts["ath_distance"] = None

    circ = coin.get("circulating_supply")
    total = coin.get("total_supply")
    if circ is not None and total:
        pct = 100 * circ / total
        reasons.append(f"Circulating supply {pct:.0f}% of total supply.")
        if pct < 10:
            red_flags.append(
                f"Only {pct:.1f}% of supply is circulating — unlock overhang.")

    # Weights: momentum and stability matter most; distance from ATH is a
    # weak signal for long-tail tokens (most are far below ATH by nature).
    weights = {"market_cap": 1.0, "volume_ratio": 1.0, "momentum": 1.5,
               "stability": 1.0, "ath_distance": 0.5}
    scored = [(v, weights[k]) for k, v in parts.items() if v is not None]
    if scored:
        score = round(sum(v * w for v, w in scored)
                      / sum(w for _, w in scored), 1)
    else:
        score = 0.0
    return _verdict(score, red_flags, reasons, parts)


def _verdict(score, red_flags, reasons, parts):
    if red_flags:
        signal = "AVOID"
    elif score >= config.SIGNAL_BUY_MIN:
        signal = "BUY"
    elif score >= config.SIGNAL_WATCH_MIN:
        signal = "WATCH"
    else:
        signal = "AVOID"
    return {
        "score": score,
        "signal": signal,
        "red_flags": red_flags,
        "reasons": reasons,
        "parts": {k: (None if v is None else round(v, 1))
                  for k, v in parts.items()},
    }

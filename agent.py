#!/usr/bin/env python3
"""LongTail Scout — 24/7 Solana long-tail market agent (CoinGecko Long Tail
hackathon, AI Agents track).

What it does:
  * `brief` — scans Solana for long-tail candidates, enriches the top few
    with live CoinGecko data, scores each with transparent rules, and writes
    a ranked brief plus one due-diligence memo per token.
  * `memo <target>` — a full due-diligence memo for one token: a Solana
    token address in keyed mode, or a CoinGecko coin id in demo mode.

Paper only: the agent never trades, never connects a wallet, never moves
funds. Every number in its output comes from a CoinGecko API call and is
cited with the endpoint it came from. Scores and BUY / WATCH / AVOID labels
are LongTail Scout's own computation, not CoinGecko fields.

Usage:
  python3 agent.py brief [--top N] [--out DIR]
  python3 agent.py memo <token-address-or-coin-id> [--out DIR]

Setup: no dependencies (Python 3.10+ stdlib only). Optional:
  cp .env.example .env   # then put COINGECKO_API_KEY=<your key> in .env
With the free Analyst key (hackathon access form) the agent uses the Pro API
and the full onchain endpoints; without a key it runs in demo mode on the
public market endpoints.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone

import config
from coingecko import CoinGeckoClient, CoinGeckoError
from render import (decision_log_entry, render_brief, render_memo_demo,
                    render_memo_onchain, write_json)
from scoring import score_demo, score_onchain


def load_dotenv(path=".env"):
    """Minimal .env loader (KEY=VALUE lines, no external dependency)."""
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def _stamp():
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")


def _slug(text):
    return "".join(ch if ch.isalnum() else "-" for ch in (text or "unknown")
                   ).strip("-").lower() or "unknown"


def _one_liner_onchain(pool, verdict):
    change = pool.get("price_change_24h_pct")
    change_txt = f"{change:+.1f}%/24h" if change is not None else "24h change n/r"
    liq = pool.get("liquidity_usd")
    liq_txt = f"liq ${liq:,.0f}" if liq else "liq n/r"
    return f"{change_txt}, {liq_txt}."


def _one_liner_demo(coin, verdict):
    change = coin.get("price_change_24h_pct")
    change_txt = f"{change:+.1f}%/24h" if change is not None else "24h change n/r"
    mcap = coin.get("market_cap_usd")
    mcap_txt = f"mcap ${mcap:,.0f}" if mcap else "mcap n/r"
    return f"{change_txt}, {mcap_txt}."


def run_brief(client, top_n, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    mode = "onchain" if client.api_key else "demo"
    entries = []

    if client.api_key:
        print("Mode: onchain (Pro API + key). Discovering trending + new pools...",
              file=sys.stderr)
        seen = {}
        for pool in client.trending_pools() + client.new_pools():
            addr = pool.get("token_address")
            if addr and addr not in seen:
                seen[addr] = pool
        candidates = sorted(
            seen.values(),
            key=lambda p: (p.get("liquidity_usd") or 0),
            reverse=True)[:top_n]
        for pool in candidates:
            address = pool["token_address"]
            print(f"Enriching {pool.get('token_symbol') or address}...",
                  file=sys.stderr)
            info = client.token_info(address)
            market = client.token_market(address)
            ohlcv = client.pool_ohlcv_24h(pool["pool_address"]) \
                if pool.get("pool_address") else {"candles": []}
            holders = client.top_holders(address)
            verdict = score_onchain(pool, info, market, ohlcv, holders)
            memo = render_memo_onchain(pool, info, market, ohlcv, holders, verdict)
            fname = f"memo-{_slug(pool.get('token_symbol') or address)}-{_stamp()}.md"
            with open(os.path.join(out_dir, fname), "w", encoding="utf-8") as fh:
                fh.write(memo)
            entries.append({
                "title": info.get("name") or pool.get("token_name") or address,
                "symbol": info.get("symbol") or pool.get("token_symbol") or "?",
                "verdict": verdict,
                "one_liner": _one_liner_onchain(pool, verdict),
                "memo_file": fname,
            })
    else:
        print("Mode: demo (public API, no key). Scanning Solana-ecosystem markets...",
              file=sys.stderr)
        rows = client.solana_markets(per_page=config.DISCOVERY_POOL)
        pool = []
        for row in rows:
            if row.get("symbol") in config.STABLE_SYMBOLS:
                continue
            mcap = row.get("market_cap_usd")
            if mcap is None or not (config.DEMO_MIN_MCAP_USD
                                    <= mcap <= config.DEMO_MAX_MCAP_USD):
                continue
            pool.append(row)
        # The solana-ecosystem category lists cross-chain projects too, so
        # keep only tokens actually deployed on Solana (platforms check
        # after enrichment, using the coin detail call we already make).
        for row in pool:
            if len(entries) >= top_n:
                break
            print(f"Enriching {row.get('name')} ({row.get('symbol')})...",
                  file=sys.stderr)
            coin = client.coin(row["coin_id"])
            # The solana-ecosystem category lists cross-chain projects too,
            # and `platforms` includes every wrapped/bridged chain, so use
            # the token's primary platform instead.
            if coin.get("asset_platform_id") != "solana":
                print(f"  skipped: primary platform is "
                      f"{coin.get('asset_platform_id') or 'unknown'}, not Solana.",
                      file=sys.stderr)
                continue
            chart = client.coin_chart_24h(row["coin_id"])
            verdict = score_demo(coin, chart)
            memo = render_memo_demo(coin, chart, verdict)
            fname = f"memo-{_slug(row.get('symbol') or row['coin_id'])}-{_stamp()}.md"
            with open(os.path.join(out_dir, fname), "w", encoding="utf-8") as fh:
                fh.write(memo)
            entries.append({
                "title": coin.get("name") or row.get("name"),
                "symbol": coin.get("symbol") or row.get("symbol"),
                "verdict": verdict,
                "one_liner": _one_liner_demo(coin, verdict),
                "memo_file": fname,
            })

    brief = render_brief(entries, mode)
    brief_file = f"brief-{_stamp()}.md"
    with open(os.path.join(out_dir, brief_file), "w", encoding="utf-8") as fh:
        fh.write(brief)
    log = decision_log_entry(mode, entries, client.calls_made)
    log_file = os.path.join(out_dir, "decisions.jsonl")
    with open(log_file, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(log) + "\n")

    print(f"\nBrief: {os.path.join(out_dir, brief_file)}")
    for entry in entries:
        print(f"  {entry['verdict']['signal']:5s} {entry['verdict']['score']:>5}/100  "
              f"{entry['title']} ({entry['symbol']}) — {entry['one_liner']}")
    print(f"Decision log appended: {log_file}")
    return 0


def run_memo(client, target, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    if client.api_key:
        address = target
        print(f"Mode: onchain. Memo for token {address}...", file=sys.stderr)
        info = client.token_info(address)
        market = client.token_market(address)
        pools = market.get("top_pools") or []
        pool = pools[0] if pools else {"token_address": address}
        ohlcv = client.pool_ohlcv_24h(pool["pool_address"]) \
            if pool.get("pool_address") else {"candles": []}
        holders = client.top_holders(address)
        verdict = score_onchain(pool, info, market, ohlcv, holders)
        memo = render_memo_onchain(pool, info, market, ohlcv, holders, verdict)
        symbol = info.get("symbol") or market.get("symbol") or address
    else:
        print(f"Mode: demo. Memo for coin id '{target}'...", file=sys.stderr)
        coin = client.coin(target)
        chart = client.coin_chart_24h(target)
        verdict = score_demo(coin, chart)
        memo = render_memo_demo(coin, chart, verdict)
        symbol = coin.get("symbol") or target

    fname = f"memo-{_slug(symbol)}-{_stamp()}.md"
    path = os.path.join(out_dir, fname)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(memo)
    log = decision_log_entry("onchain" if client.api_key else "demo", [{
        "title": symbol, "symbol": symbol, "verdict": verdict,
        "one_liner": "", "memo_file": fname}], client.calls_made)
    with open(os.path.join(out_dir, "decisions.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(log) + "\n")
    print(f"\nMemo: {path}")
    print(f"  {verdict['signal']} {verdict['score']}/100")
    for reason in verdict["reasons"]:
        print(f"  - {reason}")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="agent.py",
        description="LongTail Scout — Solana long-tail market agent (paper only).")
    sub = parser.add_subparsers(dest="command", required=True)

    brief = sub.add_parser("brief", help="scan Solana and write a ranked brief + memos")
    brief.add_argument("--top", type=int, default=config.DISCOVERY_TOP_N)
    brief.add_argument("--out", default="out")

    memo = sub.add_parser("memo", help="due-diligence memo for one token")
    memo.add_argument("target", help="token address (keyed mode) or coin id (demo mode)")
    memo.add_argument("--out", default="out")

    args = parser.parse_args(argv)
    load_dotenv()
    client = CoinGeckoClient()
    if client.api_key:
        print("CoinGecko API key detected — onchain mode (Pro API).", file=sys.stderr)
    else:
        print("No COINGECKO_API_KEY — demo mode (public endpoints).", file=sys.stderr)

    try:
        if args.command == "brief":
            return run_brief(client, args.top, args.out)
        return run_memo(client, args.target, args.out)
    except CoinGeckoError as exc:
        print(f"\nCoinGecko API error: {exc}", file=sys.stderr)
        print("Tip: without a key only the public endpoints work; with the free "
              "Analyst key set COINGECKO_API_KEY in .env for the onchain mode.",
              file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())

# LongTail Scout

**A 24/7 Solana long-tail market agent — due-diligence memos + paper signals, every number traced to CoinGecko data.**

Built for the [CoinGecko × Superteam "Long Tail" hackathon](https://superteam.fun/earn/hackathon/long-tail), **AI Agents track** (build window 1–15 Dec 2026). Paper only: the agent never trades, never connects a wallet, and never moves funds.

![Daily brief](examples/screenshot-brief.png)

## What it does

LongTail Scout watches Solana's long tail and writes like a junior analyst who shows their work:

1. **Discovers** candidates — trending + new Solana pools (keyed mode) or the highest-volume Solana-ecosystem tokens (demo mode).
2. **Enriches** each candidate with live CoinGecko data: price, liquidity, 24h volume, price change, pool age, GT Score, mint/freeze authority, holders, hourly candles.
3. **Scores** each token with transparent, published rules (see [Scoring](#scoring)) and assigns a paper signal: **BUY / WATCH / AVOID**.
4. **Writes** a ranked daily brief plus one due-diligence memo per token — every figure cited with the endpoint it came from — and a machine-readable decision log (`decisions.jsonl`).

![Due-diligence memo](examples/screenshot-memo.png)

## Quick start

No dependencies — Python 3.10+ standard library only.

```bash
git clone <this repo>
cd longtail-scout

# Scan Solana and write a brief + memos into out/
python3 agent.py brief

# One full due-diligence memo (coin id in demo mode, token address with a key)
python3 agent.py memo fight
python3 agent.py memo solana

# Top 3 instead of 5
python3 agent.py brief --top 3
```

Output lands in `out/`: `brief-YYYYMMDD-HHMM.md`, `memo-<symbol>-YYYYMMDD-HHMM.md`, and `decisions.jsonl` (appended every run).

### With the free Analyst key (recommended)

The hackathon gives every registered builder a free CoinGecko Analyst key until 31 Dec 2026 (claim it in the [access form](https://tally.so/r/4arjxO) — it asks for your Superteam Earn profile). With the key, the agent switches to the Pro API and the full onchain endpoints:

```bash
cp .env.example .env
# edit .env: COINGECKO_API_KEY=your_key_here
python3 agent.py brief
```

Without a key the agent runs in **demo mode** on the public endpoints (see [Modes](#modes)). Never commit `.env` — it is gitignored, and a leaked key disqualifies the entry.

## Modes

| | Demo mode (no key) | Onchain mode (Analyst key) |
| --- | --- | --- |
| Discovery | `coins/markets` (Solana ecosystem, by volume) | `onchain/.../trending_pools` + `new_pools` |
| Enrichment | `coins/{id}`, `coins/{id}/market_chart` | token info, token market + top pools, pool OHLCV, top holders |
| Scoring | market-data rules | onchain rules (liquidity, GT Score, mint/freeze authority, holders) |

Note (verified 11 Dec 2026): the `/onchain/*` endpoints currently return HTTP 401 without an API key, even the ones the Builder Kit lists as "All" plan — so the onchain path is only attempted when a key is present. The demo path was tested live and produces real output (see `examples/`).

## Scoring

Scores and BUY / WATCH / AVOID labels are computed by LongTail Scout from CoinGecko numbers — they are **not** CoinGecko fields.

- **BUY** ≥ 70 · **WATCH** 45–69 · **AVOID** < 45, or any hard red flag.
- **Onchain parts** (weighted): liquidity 1.5, 24h volume 1.0, momentum 1.5, pool age 0.5, GT Score 1.0, safety (mint/freeze authority) 1.5, holders 0.5.
- **Demo parts** (weighted): market cap 1.0 (band: sweet spot $10M–$100M), volume/market-cap 1.0, momentum 1.5, stability 1.0, distance from ATH 0.5.
- **Hard red flags → AVOID**: liquidity below $5,000; mint authority still live; freeze authority still live; top-10 holders above 50% of supply; 24h move beyond ±300%; circulating supply below 10% of total.
- Unknown or unreported fields are scored as neutral ("not reported") — never invented.

Full rules with exact thresholds: [`scoring.py`](scoring.py), [`config.py`](config.py).

## How CoinGecko API is used

| Need | Endpoint | Plan |
| --- | --- | --- |
| Discover trending / new Solana pools | `GET /onchain/networks/solana/trending_pools`, `new_pools` | keyed |
| Token safety: name, GT Score, mint/freeze authority, holders | `GET /onchain/networks/solana/tokens/{address}/info` | keyed |
| Token market data + top pools | `GET /onchain/networks/solana/tokens/{address}?include=top_pools` | keyed |
| Pool candles (24h, hourly) | `GET /onchain/networks/solana/pools/{pool}/ohlcv/hour` | keyed |
| Holder concentration | `GET /onchain/networks/solana/tokens/{address}/top_holders` | Analyst+ |
| Solana-ecosystem market scan | `GET /coins/markets?category=solana-ecosystem&order=volume_desc` | public |
| Coin detail (market data, platforms, ATH) | `GET /coins/{id}` | public |
| 24h price history | `GET /coins/{id}/market_chart?vs_currency=usd&days=1` | public |
| Spot price check | `GET /simple/price` | public |

CoinGecko data is the core of the product: without it there is no discovery, no enrichment, no memo. Market data by CoinGecko API.

## How Solana is used

- **Onchain mode:** all discovery and enrichment runs against Solana onchain data (`network = solana`): pools, tokens, holders, OHLCV. Token and pool addresses in every memo are Solana addresses.
- **Demo mode:** candidates are filtered to tokens whose primary platform is Solana (`asset_platform_id == "solana"`), and every memo is about a Solana token.
- No wallet is ever connected and no transaction is ever signed — the agent is a research/monitoring agent, which the track FAQ explicitly welcomes ("Does my agent have to trade? No. Research, monitoring and reporting agents are just as welcome.").

## Project structure

```
agent.py        CLI entry: `brief` and `memo`
coingecko.py    API client — Pro/public switch, rate limiting, disk cache,
                defensive parsers for every endpoint
scoring.py      Transparent scoring rules + BUY/WATCH/AVOID signals
render.py       Markdown memos/briefs + JSON decision log (every figure cited)
config.py       Thresholds, endpoints, rate limits
examples/       Real outputs from a live demo-mode run (11 Dec 2026) + screenshots
.env.example    COINGECKO_API_KEY= (empty — fill your own, never commit a key)
```

## Examples

Real outputs from a live run (demo mode, 11 Dec 2026, 19 API calls):

- [`examples/brief-example.md`](examples/brief-example.md) — ranked brief: FIGHT 79.0 BUY, WIF 71.1 BUY, JTO 69.1 WATCH, PENGU 67.6 WATCH, TRUMP 63.7 WATCH.
- [`examples/memo-example.md`](examples/memo-example.md) — full FIGHT memo.
- [`examples/decisions-example.jsonl`](examples/decisions-example.jsonl) — decision log.

## Built during the hackathon

Written fresh 11 Dec 2026 for this hackathon (build window 1–15 Dec). The Builder Kit's `market-agent` recipe was a guide for which endpoints matter — no recipe code was copied; the client, scoring rules, and rendering are original. Existing work by the author (a BTC paper-trading bot and a forecasting bot) informed the design but contributed no code.

## License

MIT — see [LICENSE](LICENSE).

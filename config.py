"""Configuration for LongTail Scout.

All thresholds are ours (LongTail Scout's own scoring rules), not CoinGecko
fields. Every number the agent reports comes from a CoinGecko API call; the
scores and BUY / WATCH / AVOID labels are computed locally from those numbers.
"""

AGENT_NAME = "LongTail Scout"
AGENT_VERSION = "0.1.0"
USER_AGENT = "LongTailScout/0.1.0 (CoinGecko Long Tail hackathon; +https://github.com/fajarsapto/longtail-scout)"

# CoinGecko API. With COINGECKO_API_KEY set (free Analyst key from the
# hackathon access form) the Pro base is used and the full onchain endpoints
# unlock. Without a key the agent runs in demo mode on the public endpoints.
PUBLIC_BASE = "https://api.coingecko.com/api/v3"
PRO_BASE = "https://pro-api.coingecko.com/api/v3"
NETWORK = "solana"

# Rate limiting for the no-key public API (conservative: ~30 calls/min max).
MIN_INTERVAL_SECONDS = 2.0
MAX_RETRIES = 3

# Cache TTLs (seconds) under .cache/
TTL_TRENDING = 600
TTL_TOKEN_INFO = 3600
TTL_TOKEN_MARKET = 300
TTL_OHLCV = 600
TTL_COIN = 300
TTL_CHART = 600

# --- Discovery ---
DISCOVERY_TOP_N = 5          # candidates enriched per brief
DISCOVERY_POOL = 50          # raw rows fetched before filtering (demo mode)
DEMO_MIN_MCAP_USD = 1_000_000
DEMO_MAX_MCAP_USD = 500_000_000
STABLE_SYMBOLS = {"USDT", "USDC", "DAI", "FDUSD", "TUSD", "USDE", "USD1", "PYUSD"}

# --- Scoring (onchain mode), 0-100 points ---
# Liquidity (reserve_in_usd)
SCORE_LIQ_FULL = 100_000      # >= this: full points
SCORE_LIQ_MIN = 5_000         # below this: hard red flag
# 24h volume
SCORE_VOL_FULL = 50_000
# Pool age
SCORE_AGE_FULL_DAYS = 7
# GT Score (CoinGecko trust score, 0-100)
SCORE_GT_FULL = 70
# Holders
SCORE_HOLDERS_FULL = 1_000

# --- Scoring (demo mode, market data), 0-100 points ---
# Market cap uses a band (see scoring._band_mcap): sweet spot $10M-$100M.
SCORE_VOL_MCAP_FULL = 0.30    # 24h volume / market cap >= this: full points

# --- Signals ---
SIGNAL_BUY_MIN = 70
SIGNAL_WATCH_MIN = 45
# A 24h move beyond this (either direction) is flagged as extreme.
EXTREME_MOVE_PCT = 300.0

"""CoinGecko API client for LongTail Scout.

Two modes:
  * Keyed mode (COINGECKO_API_KEY set, e.g. the free Analyst key from the
    hackathon access form): Pro base URL + header, full onchain endpoints
    (trending pools, new pools, token info, top pools, OHLCV, top holders).
  * Demo mode (no key): public base URL, classic market endpoints
    (coins/markets for the Solana ecosystem, coins/{id}, market_chart,
    simple/price, search/trending).

As of 11 Dec 2026 the /onchain/* endpoints return HTTP 401 without an API
key, even the ones the Builder Kit lists as "All" plan, so the onchain path
is only attempted when a key is present. Every parser here is defensive:
unknown or missing fields become "not reported" instead of crashing, because
the exact response shapes can evolve.

Rate limiting: at most one request per MIN_INTERVAL_SECONDS, with retries on
HTTP 429 honouring Retry-After. A small on-disk JSON cache (.cache/) avoids
re-fetching the same resource inside its TTL.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

import config

PUBLIC_BASE = config.PUBLIC_BASE
PRO_BASE = config.PRO_BASE


def _num(value, default=None):
    """Best-effort float conversion; returns default for None/garbage."""
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _int(value, default=None):
    result = _num(value, None)
    return default if result is None else int(result)


def _str(value, default=None):
    if value is None:
        return default
    return str(value)


def _nested(mapping, *keys, default=None):
    """Walk nested dicts safely; returns default if any step is missing."""
    current = mapping
    for key in keys:
        if not isinstance(current, dict):
            return default
        current = current.get(key)
        if current is None:
            return default
    return current


class CoinGeckoError(Exception):
    """Raised when the API call fails after retries."""


class CoinGeckoClient:
    def __init__(self, api_key=None, cache_dir=".cache",
                 min_interval=config.MIN_INTERVAL_SECONDS):
        self.api_key = api_key or os.environ.get("COINGECKO_API_KEY") or None
        self.base = PRO_BASE if self.api_key else PUBLIC_BASE
        self.cache_dir = cache_dir
        self.min_interval = min_interval
        self._last_call = 0.0
        self.calls_made = []  # (endpoint, status) — used by the decision log
        os.makedirs(cache_dir, exist_ok=True)

    # -- plumbing ---------------------------------------------------------
    def _cache_path(self, path, params):
        raw = path + "?" + urllib.parse.urlencode(sorted(params.items()))
        digest = hashlib.sha256(raw.encode()).hexdigest()[:16]
        safe = path.strip("/").replace("/", "_")
        return os.path.join(self.cache_dir, f"{safe}_{digest}.json")

    def _cache_get(self, cache_path, ttl):
        try:
            if time.time() - os.path.getmtime(cache_path) > ttl:
                return None
            with open(cache_path, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return None

    def _cache_put(self, cache_path, payload):
        try:
            with open(cache_path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh)
        except OSError:
            pass

    def get(self, path, params=None, ttl=300, use_cache=True):
        """GET one CoinGecko endpoint. Returns parsed JSON."""
        params = dict(params or {})
        cache_path = self._cache_path(path, params)
        if use_cache:
            cached = self._cache_get(cache_path, ttl)
            if cached is not None:
                return cached

        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        headers = {"User-Agent": config.USER_AGENT, "Accept": "application/json"}
        if self.api_key:
            headers["x-cg-pro-api-key"] = self.api_key

        last_error = None
        for attempt in range(config.MAX_RETRIES + 1):
            wait = self.min_interval - (time.time() - self._last_call)
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.time()
            try:
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=30) as resp:
                    payload = json.load(resp)
                self.calls_made.append((path, resp.status))
                if use_cache:
                    self._cache_put(cache_path, payload)
                return payload
            except urllib.error.HTTPError as exc:
                self.calls_made.append((path, exc.code))
                body = exc.read()[:300].decode("utf-8", "replace")
                last_error = CoinGeckoError(
                    f"{path} -> HTTP {exc.code}: {body}")
                if exc.code == 429 and attempt < config.MAX_RETRIES:
                    retry_after = exc.headers.get("Retry-After")
                    time.sleep(float(retry_after) if retry_after else 30)
                    continue
                raise last_error
            except (urllib.error.URLError, TimeoutError, ValueError) as exc:
                last_error = CoinGeckoError(f"{path} -> {exc}")
                if attempt < config.MAX_RETRIES:
                    time.sleep(5 * (attempt + 1))
                    continue
                raise last_error
        raise last_error

    # -- onchain discovery (needs API key) -------------------------------
    def trending_pools(self):
        payload = self.get(
            f"/onchain/networks/{config.NETWORK}/trending_pools",
            {"include": "base_token,dex"}, ttl=config.TTL_TRENDING)
        return [_parse_pool(item, payload) for item in payload.get("data", [])]

    def new_pools(self):
        payload = self.get(
            f"/onchain/networks/{config.NETWORK}/new_pools",
            {"include": "base_token,dex"}, ttl=config.TTL_TRENDING)
        return [_parse_pool(item, payload) for item in payload.get("data", [])]

    def token_info(self, address):
        payload = self.get(
            f"/onchain/networks/{config.NETWORK}/tokens/{address}/info",
            ttl=config.TTL_TOKEN_INFO)
        attrs = _nested(payload, "data", "attributes", default={}) or {}
        return {
            "source": f"GET /onchain/networks/{config.NETWORK}/tokens/{{address}}/info",
            "name": _str(attrs.get("name")),
            "symbol": _str(attrs.get("symbol")),
            "image_url": _str(attrs.get("image_url")),
            "coingecko_coin_id": _str(attrs.get("coingecko_coin_id")),
            "gt_score": _num(attrs.get("gt_score")),
            "description": _str(attrs.get("description")),
            "websites": attrs.get("websites") or [],
            "mint_authority": _str(attrs.get("mint_authority")),
            "mint_authority_reported": "mint_authority" in attrs,
            "freeze_authority": _str(attrs.get("freeze_authority")),
            "freeze_authority_reported": "freeze_authority" in attrs,
            "holders_count": _int(
                attrs.get("holders_count", attrs.get("holder_count"))),
        }

    def token_market(self, address):
        payload = self.get(
            f"/onchain/networks/{config.NETWORK}/tokens/{address}",
            {"include": "top_pools"}, ttl=config.TTL_TOKEN_MARKET)
        attrs = _nested(payload, "data", "attributes", default={}) or {}
        pools = []
        for item in payload.get("included", []) or []:
            if item.get("type") == "pool":
                pools.append(_parse_pool(item, payload))
        return {
            "source": f"GET /onchain/networks/{config.NETWORK}/tokens/{{address}}?include=top_pools",
            "name": _str(attrs.get("name")),
            "symbol": _str(attrs.get("symbol")),
            "price_usd": _num(attrs.get("price_usd")),
            "fdv_usd": _num(attrs.get("fdv_usd")),
            "market_cap_usd": _num(attrs.get("market_cap_usd")),
            "volume_24h_usd": _num(_nested(attrs, "volume_usd", "h24")),
            "price_change_24h_pct": _num(
                _nested(attrs, "price_change_percentage", "h24")),
            "total_reserve_usd": _num(attrs.get("total_reserve_in_usd")),
            "top_pools": pools,
        }

    def pool_ohlcv_24h(self, pool_address, timeframe="hour"):
        payload = self.get(
            f"/onchain/networks/{config.NETWORK}/pools/{pool_address}/ohlcv/{timeframe}",
            {"aggregate": 1, "limit": 24}, ttl=config.TTL_OHLCV)
        rows = _nested(payload, "data", "attributes", "ohlcv_list", default=[]) or []
        candles = []
        for row in rows:
            if len(row) >= 6:
                candles.append({
                    "timestamp": _int(row[0]),
                    "open": _num(row[1]), "high": _num(row[2]),
                    "low": _num(row[3]), "close": _num(row[4]),
                    "volume": _num(row[5]),
                })
        return {
            "source": f"GET /onchain/networks/{config.NETWORK}/pools/{{pool}}/ohlcv/{timeframe}",
            "candles": candles,
        }

    def top_holders(self, address):
        """Analyst+ endpoint; best effort — returns None when unavailable."""
        try:
            payload = self.get(
                f"/onchain/networks/{config.NETWORK}/tokens/{address}/top_holders",
                ttl=config.TTL_TOKEN_INFO)
        except CoinGeckoError:
            return None
        holders = []
        data = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(data, dict):
            # Live shape (verified 12 Dec 2026): a single object whose
            # attributes.holders is the list; each entry carries address,
            # amount (balance) and percentage (share of supply).
            attrs = data.get("attributes", {}) or {}
            raw = attrs.get("holders") or []
        elif isinstance(data, list):
            # Alternate shape: list of {attributes: {...}} items.
            raw = data
        else:
            raw = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            attrs = item.get("attributes", item) or {}
            holders.append({
                "address": _str(attrs.get("address")),
                "balance": _num(attrs.get("balance", attrs.get("amount"))),
                "share_pct": _num(attrs.get(
                    "percentage_of_supply",
                    attrs.get("share", attrs.get("percentage")))),
            })
        return {
            "source": f"GET /onchain/networks/{config.NETWORK}/tokens/{{address}}/top_holders",
            "holders": holders,
        }

    # -- demo-mode discovery & enrichment (no key) -----------------------
    def solana_markets(self, per_page=25):
        payload = self.get(
            "/coins/markets",
            {"vs_currency": "usd", "category": "solana-ecosystem",
             "order": "volume_desc", "per_page": per_page, "page": 1,
             "price_change_percentage": "24h"},
            ttl=config.TTL_COIN)
        return [_parse_market_coin(item) for item in payload or []]

    def coin(self, coin_id):
        payload = self.get(
            f"/coins/{coin_id}",
            {"localization": "false", "tickers": "false",
             "market_data": "true", "community_data": "false",
             "developer_data": "false", "sparkline": "false"},
            ttl=config.TTL_COIN)
        return _parse_coin_detail(payload)

    def coin_chart_24h(self, coin_id):
        payload = self.get(
            f"/coins/{coin_id}/market_chart",
            {"vs_currency": "usd", "days": 1}, ttl=config.TTL_CHART)
        prices = payload.get("prices", []) or []
        volumes = payload.get("total_volumes", []) or []
        return {
            "source": f"GET /coins/{{id}}/market_chart?vs_currency=usd&days=1",
            "prices": [(int(ts), _num(price)) for ts, price in prices
                       if _num(price) is not None],
            "volumes": [(int(ts), _num(vol)) for ts, vol in volumes
                        if _num(vol) is not None],
        }

    def simple_price(self, coin_id):
        payload = self.get(
            "/simple/price",
            {"ids": coin_id, "vs_currencies": "usd",
             "include_24hr_change": "true"}, ttl=60)
        entry = payload.get(coin_id, {}) or {}
        return {
            "source": "GET /simple/price",
            "price_usd": _num(entry.get("usd")),
            "change_24h_pct": _num(entry.get("usd_24h_change")),
        }


# -- parsers (defensive; unknown fields -> None) -------------------------

def _parse_pool(item, payload):
    attrs = item.get("attributes", {}) or {}
    rel = item.get("relationships", {}) or {}
    base = _nested(rel, "base_token", "data", "id", default="")
    token_address = base.replace(f"{config.NETWORK}_", "") if base else None
    token = _find_included(payload, "token", base)
    token_attrs = (token or {}).get("attributes", {}) or {}
    created = _str(attrs.get("pool_created_at"))
    return {
        "source": "GET /onchain/networks/solana/trending_pools|new_pools",
        "pool_address": _str(attrs.get("address")),
        "pool_name": _str(attrs.get("name")),
        "token_address": token_address or _str(token_attrs.get("address")),
        "token_name": _str(token_attrs.get("name")),
        "token_symbol": _str(token_attrs.get("symbol")),
        "price_usd": _num(attrs.get("base_token_price_usd"),
                          _num(token_attrs.get("price_usd"))),
        "liquidity_usd": _num(attrs.get("reserve_in_usd")),
        "volume_24h_usd": _num(_nested(attrs, "volume_usd", "h24")),
        "price_change_24h_pct": _num(
            _nested(attrs, "price_change_percentage", "h24")),
        "fdv_usd": _num(attrs.get("fdv_usd")),
        "market_cap_usd": _num(attrs.get("market_cap_usd")),
        "pool_created_at": created,
        "dex": _str(_nested(rel, "dex", "data", "id")),
        "buys_24h": _int(_nested(attrs, "transactions", "h24", "buys")),
        "sells_24h": _int(_nested(attrs, "transactions", "h24", "sells")),
    }


def _find_included(payload, item_type, item_id):
    for item in payload.get("included", []) or []:
        if item.get("type") == item_type and item.get("id") == item_id:
            return item
    return None


def _parse_market_coin(item):
    return {
        "source": "GET /coins/markets?category=solana-ecosystem&order=volume_desc",
        "coin_id": _str(item.get("id")),
        "name": _str(item.get("name")),
        "symbol": (_str(item.get("symbol")) or "").upper(),
        "price_usd": _num(item.get("current_price")),
        "market_cap_usd": _num(item.get("market_cap")),
        "fdv_usd": _num(item.get("fully_diluted_valuation")),
        "volume_24h_usd": _num(item.get("total_volume")),
        "price_change_24h_pct": _num(item.get("price_change_percentage_24h")),
        "high_24h_usd": _num(item.get("high_24h")),
        "low_24h_usd": _num(item.get("low_24h")),
        "ath_usd": _num(item.get("ath")),
        "ath_change_pct": _num(item.get("ath_change_percentage")),
        "circulating_supply": _num(item.get("circulating_supply")),
        "total_supply": _num(item.get("total_supply")),
    }


def _parse_coin_detail(payload):
    market = payload.get("market_data", {}) or {}
    return {
        "source": "GET /coins/{id}",
        "coin_id": _str(payload.get("id")),
        "name": _str(payload.get("name")),
        "symbol": (_str(payload.get("symbol")) or "").upper(),
        "price_usd": _num(_nested(market, "current_price", "usd")),
        "market_cap_usd": _num(_nested(market, "market_cap", "usd")),
        "fdv_usd": _num(_nested(market, "fully_diluted_valuation", "usd")),
        "volume_24h_usd": _num(_nested(market, "total_volume", "usd")),
        "price_change_24h_pct": _num(
            _nested(market, "price_change_percentage_24h")),
        "price_change_7d_pct": _num(
            _nested(market, "price_change_percentage_7d")),
        "high_24h_usd": _num(_nested(market, "high_24h", "usd")),
        "low_24h_usd": _num(_nested(market, "low_24h", "usd")),
        "ath_usd": _num(_nested(market, "ath", "usd")),
        "ath_change_pct": _num(_nested(market, "ath_change_percentage", "usd")),
        "circulating_supply": _num(market.get("circulating_supply")),
        "total_supply": _num(market.get("total_supply")),
        "max_supply": _num(market.get("max_supply")),
        "categories": payload.get("categories") or [],
        "description": _str(_nested(payload, "description", "en")),
        "links": payload.get("links") or {},
        "platforms": payload.get("platforms") or {},
        "asset_platform_id": _str(payload.get("asset_platform_id")),
    }

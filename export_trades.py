#!/usr/bin/env python3
"""
polycsv — Export any Polymarket user's trading activity to CSV.

No API key or private key required — uses only public endpoints.

Usage:
    python export_trades.py 0xYourWalletAddress
    python export_trades.py 0xAddr --start 2025-01-01 --end 2025-06-30
    python export_trades.py 0xAddr -o trades.csv
"""

import argparse
import csv
import json
import sys
import time
from datetime import datetime, timezone

import requests

CLOB_API = "https://clob.polymarket.com"
GAMMA_API = "https://gamma-api.polymarket.com"
END_CURSOR = "LTE="

CSV_FIELDS = [
    "timestamp",
    "market_title",
    "market_category",
    "outcome",
    "action",
    "shares",
    "price",
    "cost",
    "market_close_date",
    "resolved",
    "won",
    "profit_loss",
]


# ── Fetch trades (public, no auth) ───────────────────────────────────────────


def fetch_trades(address: str, after: int | None, before: int | None) -> list[dict]:
    """
    Fetch all trades for a given maker_address from the CLOB public API.
    Handles pagination via next_cursor.  `after`/`before` are unix timestamps.
    """
    print(f"Fetching trades for {address}...")
    all_trades: list[dict] = []
    cursor = "MA=="

    while cursor != END_CURSOR:
        params: dict = {"maker_address": address, "next_cursor": cursor}
        if after is not None:
            params["after"] = after
        if before is not None:
            params["before"] = before

        r = requests.get(f"{CLOB_API}/data/trades", params=params, timeout=30)
        r.raise_for_status()
        body = r.json()

        data = body.get("data", [])
        all_trades.extend(data)
        cursor = body.get("next_cursor", END_CURSOR)

        if len(all_trades) % 500 < len(data):
            print(f"  {len(all_trades)} trades so far...")

    print(f"  Found {len(all_trades)} trades total.")
    return all_trades


# ── Gamma API helpers (public, no auth) ───────────────────────────────────────

_market_cache: dict = {}


def get_market(condition_id: str) -> dict | None:
    """Look up a market by condition_id via the Gamma API. Results are cached."""
    if condition_id in _market_cache:
        return _market_cache[condition_id]

    market = None
    try:
        r = requests.get(
            f"{GAMMA_API}/markets",
            params={"condition_ids": condition_id},
            timeout=15,
        )
        r.raise_for_status()
        data = r.json()
        if data:
            market = data[0]
    except Exception as e:
        print(f"  Warning: could not fetch market {condition_id[:16]}…: {e}")

    _market_cache[condition_id] = market
    time.sleep(0.1)  # gentle rate-limiting
    return market


def _json_field(market: dict, field: str) -> list:
    """Parse a JSON-encoded list field from a market dict."""
    val = market.get(field, "[]")
    if isinstance(val, str):
        try:
            return json.loads(val)
        except json.JSONDecodeError:
            return []
    return val or []


# ── Trade enrichment ──────────────────────────────────────────────────────────


def resolve_outcome(market: dict | None, asset_id: str) -> str:
    """Map a CLOB token_id to the outcome name (e.g. 'Yes' / 'No')."""
    if not market:
        return "Unknown"
    tokens = _json_field(market, "clobTokenIds")
    outcomes = _json_field(market, "outcomes")
    for i, tid in enumerate(tokens):
        if str(tid) == str(asset_id) and i < len(outcomes):
            return outcomes[i]
    return "Unknown"


def resolution_status(market: dict | None, outcome_name: str) -> tuple[str, str]:
    """Return (resolved, won) based on current market state."""
    if not market or not market.get("closed"):
        return ("No", "Pending")

    outcomes = _json_field(market, "outcomes")
    prices = _json_field(market, "outcomePrices")

    for i, name in enumerate(outcomes):
        if name == outcome_name and i < len(prices):
            try:
                p = float(prices[i])
            except (ValueError, TypeError):
                return ("Yes", "Pending")
            if p >= 0.99:
                return ("Yes", "Yes")
            elif p <= 0.01:
                return ("Yes", "No")
            return ("Yes", "Pending")

    return ("Yes", "Pending")


def calc_pnl(action: str, shares: str, price: str, won: str) -> str | float:
    """
    Compute profit/loss for a single trade if the market is resolved.

    BUY  + Won  → payout $1/share, profit = shares*(1-price)
    BUY  + Lost → lost the cost, pnl = -(shares*price)
    SELL + Won  → gave up $1/share payout, pnl = shares*(price-1)
    SELL + Lost → sold worthless shares, pnl = shares*price
    """
    if won == "Pending":
        return ""
    s, p = float(shares), float(price)
    if action == "BUY":
        return round(s * (1 - p), 4) if won == "Yes" else round(-(s * p), 4)
    else:  # SELL
        return round(s * (p - 1), 4) if won == "Yes" else round(s * p, 4)


def fmt_date(iso: str) -> str:
    """Convert an ISO date string to a readable format."""
    if not iso:
        return ""
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return dt.strftime("%Y-%m-%d %H:%M UTC")
    except ValueError:
        return iso


# ── Build & write CSV ─────────────────────────────────────────────────────────


def build_rows(trades: list[dict]) -> list[dict]:
    """Enrich raw trades with market metadata and produce CSV-ready rows."""
    condition_ids = {t.get("market", "") for t in trades if t.get("market")}
    print(f"Fetching info for {len(condition_ids)} markets...")
    for i, cid in enumerate(condition_ids, 1):
        get_market(cid)
        if i % 25 == 0:
            print(f"  {i}/{len(condition_ids)}")
    print("  Done.")

    rows = []
    for t in trades:
        mid = t.get("market", "")
        aid = t.get("asset_id", "")
        mkt = _market_cache.get(mid)

        outcome = t.get("outcome") or resolve_outcome(mkt, aid)
        action = t.get("side", "").upper()
        shares = t.get("size", "0")
        price = t.get("price", "0")
        cost = round(float(shares) * float(price), 4)

        resolved, won = resolution_status(mkt, outcome)
        pnl = calc_pnl(action, shares, price, won)

        rows.append(
            {
                "timestamp": t.get("match_time")
                or t.get("created_at")
                or t.get("timestamp", ""),
                "market_title": mkt.get("question", "") if mkt else "",
                "market_category": mkt.get("category", "") if mkt else "",
                "outcome": outcome,
                "action": action,
                "shares": shares,
                "price": price,
                "cost": cost,
                "market_close_date": fmt_date(mkt.get("endDate", "")) if mkt else "",
                "resolved": resolved,
                "won": won,
                "profit_loss": pnl,
            }
        )

    rows.sort(key=lambda r: r["timestamp"])
    return rows


def write_csv(rows: list[dict], path: str):
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"\nExported {len(rows)} trades -> {path}")


# ── Helpers ───────────────────────────────────────────────────────────────────


def parse_date(s: str) -> int:
    """Parse a YYYY-MM-DD string to a unix timestamp."""
    dt = datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


# ── CLI ───────────────────────────────────────────────────────────────────────


def main():
    parser = argparse.ArgumentParser(
        description="Export any Polymarket user's trading activity to CSV"
    )
    parser.add_argument(
        "address",
        help="Wallet address (0x…) of the user whose trades to export",
    )
    parser.add_argument(
        "--start",
        default=None,
        help="Start date (YYYY-MM-DD). Only include trades on or after this date.",
    )
    parser.add_argument(
        "--end",
        default=None,
        help="End date (YYYY-MM-DD). Only include trades on or before this date.",
    )
    parser.add_argument(
        "-o",
        "--output",
        default=None,
        help="Output CSV filename (default: trades_<address>.csv)",
    )
    args = parser.parse_args()

    addr = args.address.strip()
    if not addr.startswith("0x") or len(addr) != 42:
        sys.exit("Error: address must be a 42-character hex string starting with 0x")

    after = parse_date(args.start) if args.start else None
    before = parse_date(args.end) if args.end else None
    out = args.output or f"trades_{addr[:10]}.csv"

    trades = fetch_trades(addr, after, before)

    if not trades:
        print("No trades found for this address/date range.")
        return

    rows = build_rows(trades)
    write_csv(rows, out)


if __name__ == "__main__":
    main()

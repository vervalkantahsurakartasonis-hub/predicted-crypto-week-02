"""Steady Basket Crypto - live spot basket bot for predicted.gg (predicted-crypto-week-02).

Strategy (built for MPPM gamma=10, which heavily penalises variance):
  * Diversified spot basket, long only, no leverage, no perps, no funding, no liquidation risk.
  * Target weights sum to ~55% gross exposure; the rest stays in cash as a variance damper.
  * Wide rebalance band (25% relative) so the bot only trades on real drift, not noise.
  * Daily profit trim: once equity is +0.6% above the UTC-day baseline, sell 25% of every
    position once that day, locking in gains and cutting gross exposure.
  * Drawdown de-risk: equity -3% from start halves targets, -6% quarters them.
  * Per-symbol stop: a coin 10% below its recorded entry price is halved once per day.

The bot is idempotent and safe to rerun on a schedule (e.g. hourly): one cycle per
invocation, state (order counter, day baseline, entry prices, trim/stop markers) kept in a
local state file outside the repo. Every race order is tagged mf1.<commit8>.<n>.

Usage:
  python3 bot.py --commit8 <first-8-hex-of-submitted-commit> [--dry-run]

Credentials (never committed): CT_API_KEY env, or AGENT_FILE pointing at a mode-600 JSON
file holding {"api_key": ...} (default ~/workspace/tools/predicted-week/crypto02-agent.json).
Prices: Kraken public ticker (predicted.gg serves no quotes). Stdlib only.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

API = os.environ.get("PREDICTED_API_URL", "").strip() or "https://api.predicted.gg"
UA = "predicted-crypto-week-02-bot"
COMMIT8_RE = re.compile(r"^[0-9a-f]{8}$")

# Target weight per symbol, fraction of equity. Sum = 0.55 gross.
TARGETS: dict[str, float] = {
    "BTC-USD": 0.16,
    "ETH-USD": 0.11,
    "SOL-USD": 0.06,
    "XRP-USD": 0.04,
    "DOGE-USD": 0.03,
    "ADA-USD": 0.03,
    "LINK-USD": 0.03,
    "AVAX-USD": 0.03,
    "LTC-USD": 0.03,
    "DOT-USD": 0.03,
}
GROSS_CAP = 0.60          # never let buys push gross exposure past this
REBALANCE_BAND = 0.25     # trade only if a position is >25% (relative) off target
MIN_NOTIONAL = 300.0      # ignore dust orders below $300
TRIM_TRIGGER = 0.006      # +0.6% vs UTC-day baseline -> trim once
TRIM_FRACTION = 0.25      # sell 25% of each position on trim
STOP_DROP = 0.10          # coin -10% vs entry -> halve once per day


def api_key() -> str:
    key = os.environ.get("CT_API_KEY", "").strip()
    if key:
        return key
    path = Path(os.environ.get(
        "AGENT_FILE",
        str(Path.home() / "workspace/tools/predicted-week/crypto02-agent.json"),
    )).expanduser()
    doc = json.loads(path.read_text(encoding="utf-8"))
    key = str(doc.get("api_key") or "")
    if not key:
        raise RuntimeError(f"no api_key in {path}")
    return key


def api(method: str, path: str, key: str, payload: dict | None = None) -> dict:
    data = None if payload is None else json.dumps(payload).encode()
    req = Request(
        API.rstrip("/") + path,
        data=data,
        method=method,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": UA,
            "Authorization": f"Bearer {key}",
        },
    )
    try:
        with urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode())
    except HTTPError as exc:
        body = exc.read().decode(errors="replace")
        raise RuntimeError(f"HTTP {exc.code} {path}: {body[:300]}") from exc


def kraken_prices(symbols: list[str]) -> dict[str, float]:
    pairs = ",".join(s.replace("-USD", "/USD") for s in symbols)
    url = f"https://api.kraken.com/0/public/Ticker?assetVersion=1&pair={pairs}"
    req = Request(url, headers={"Accept": "application/json", "User-Agent": UA})
    with urlopen(req, timeout=20) as resp:
        doc = json.loads(resp.read().decode())
    if doc.get("error"):
        raise RuntimeError(f"Kraken: {doc['error']}")
    out: dict[str, float] = {}
    for sym in symbols:
        tick = (doc.get("result") or {}).get(sym.replace("-USD", "/USD"))
        if not tick:
            continue
        ask, bid = float(tick["a"][0]), float(tick["b"][0])
        if ask > 0 and bid > 0:
            out[sym] = (ask + bid) / 2.0
    return out


def state_path() -> Path:
    raw = os.environ.get("BOT_STATE", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".local/state/steady-basket-crypto/state.json"


def load_state() -> dict:
    p = state_path()
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
    return {}


def save_state(state: dict) -> None:
    p = state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(p)


def floor_qty(qty: float) -> str:
    return f"{math.floor(qty * 1e6 + 1e-9) / 1e6:.6f}"


def main() -> int:
    ap = argparse.ArgumentParser(description="Steady Basket Crypto bot (one cycle per run)")
    ap.add_argument("--commit8", default=os.environ.get("RACE_COMMIT8", ""))
    ap.add_argument("--dry-run", action="store_true", help="print planned orders, send none")
    args = ap.parse_args()
    commit8 = args.commit8.strip().lower()
    if not COMMIT8_RE.match(commit8):
        print("commit8 must be the first 8 hex chars of the submitted commit", file=sys.stderr)
        return 2

    key = api_key()
    state = load_state()
    now = datetime.now(timezone.utc)
    today = now.strftime("%Y-%m-%d")
    # Order counter: never reuse a client_order_id, even if state is lost.
    seq = max(int(state.get("seq", 0)), int(time.time()))

    account = api("GET", "/v1/account", key)
    equity = float(account.get("equity") or 0)
    cash = float(account.get("cash") or 0)
    if equity <= 0:
        print("equity unavailable", file=sys.stderr)
        return 1
    if "start_equity" not in state:
        state["start_equity"] = equity
    if state.get("day") != today:
        state["day"] = today
        state["day_baseline"] = equity
        state["trimmed_day"] = None
        state["stopped"] = {}
    start_equity = float(state["start_equity"])
    baseline = float(state.get("day_baseline") or equity)

    pos_doc = api("GET", "/v1/positions", key)
    positions: dict[str, dict] = {}
    for item in pos_doc.get("items", []):
        positions[str(item["symbol"])] = {
            "qty": float(item.get("qty") or 0),
            "qty_text": str(item.get("qty") or "0"),
        }

    prices = kraken_prices(list(TARGETS))
    missing = [s for s in TARGETS if s not in prices]
    if missing:
        print(f"no Kraken price for: {', '.join(missing)}", file=sys.stderr)

    # Drawdown de-risk scale.
    dd = equity / start_equity - 1.0
    scale = 0.25 if dd <= -0.06 else 0.5 if dd <= -0.03 else 1.0

    gross_value = sum(
        positions.get(s, {}).get("qty", 0.0) * prices.get(s, 0.0) for s in TARGETS
    )
    print(f"[{now.isoformat()}] equity={equity:.2f} cash={cash:.2f} "
          f"gross={gross_value:.2f} ({gross_value / equity:.1%}) dd={dd:.2%} scale={scale}")

    entry_prices: dict[str, float] = state.get("entry_prices", {})
    stopped: dict[str, str] = state.get("stopped", {})
    planned: list[dict] = []  # {symbol, side, notional|qty, reason}

    # 1) Daily profit trim.
    trimming = (
        equity >= baseline * (1 + TRIM_TRIGGER)
        and state.get("trimmed_day") != today
        and gross_value > 0
    )
    if trimming:
        for sym in TARGETS:
            pos = positions.get(sym)
            if pos and pos["qty"] > 0 and sym in prices:
                planned.append({"symbol": sym, "side": "sell",
                                "qty": floor_qty(pos["qty"] * TRIM_FRACTION),
                                "reason": "daily-trim"})
        state["trimmed_day"] = today

    # 2) Per-symbol stops (skip symbols already being trimmed).
    trimmed_syms = {p["symbol"] for p in planned}
    for sym in TARGETS:
        pos = positions.get(sym)
        entry = entry_prices.get(sym)
        if (pos and pos["qty"] > 0 and entry and sym in prices
                and prices[sym] <= entry * (1 - STOP_DROP)
                and stopped.get(sym) != today and sym not in trimmed_syms):
            planned.append({"symbol": sym, "side": "sell",
                            "qty": floor_qty(pos["qty"] * 0.5),
                            "reason": "stop-halve"})
            stopped[sym] = today

    # 3) Rebalance toward targets (only when not trimming: trimming day stays trimmed).
    if not trimming:
        sold_syms = {p["symbol"] for p in planned}
        for sym, weight in TARGETS.items():
            if sym not in prices or sym in sold_syms:
                continue
            target_value = equity * weight * scale
            current_value = positions.get(sym, {}).get("qty", 0.0) * prices[sym]
            delta = target_value - current_value
            band = max(MIN_NOTIONAL, REBALANCE_BAND * target_value)
            if abs(delta) < band:
                continue
            if delta > 0:
                room = equity * GROSS_CAP - gross_value
                notional = min(delta, room, cash)
                if notional < MIN_NOTIONAL:
                    continue
                planned.append({"symbol": sym, "side": "buy",
                                "notional": f"{notional:.2f}", "reason": "rebalance"})
                gross_value += notional
                cash -= notional
            else:
                qty = min(positions[sym]["qty"], abs(delta) / prices[sym])
                if qty * prices[sym] < MIN_NOTIONAL:
                    continue
                planned.append({"symbol": sym, "side": "sell",
                                "qty": floor_qty(qty), "reason": "rebalance"})

    if not planned:
        print("no orders: basket inside bands, no trim/stop trigger")
    placed = filled = 0
    for order in planned:
        seq += 1
        coid = f"mf1.{commit8}.{seq}"
        payload = {
            "client_order_id": coid,
            "symbol": order["symbol"],
            "asset_class": "crypto",
            "side": order["side"],
            "type": "market",
            "time_in_force": "gtc",
        }
        if order["side"] == "buy":
            payload["notional"] = order["notional"]
            size = f"${order['notional']}"
        else:
            payload["qty"] = order["qty"]
            size = order["qty"]
        if args.dry_run:
            print(f"DRY {order['side']} {size} {order['symbol']} {coid} ({order['reason']})")
            continue
        try:
            accepted = api("POST", "/v1/orders", key, payload)
        except RuntimeError as exc:
            print(f"REFUSED {order['side']} {size} {order['symbol']} {coid}: {exc}",
                  file=sys.stderr)
            continue
        placed += 1
        o = accepted.get("order") or {}
        status = str(o.get("status", "accepted"))
        filled_qty = o.get("filled_qty") or o.get("filled") or ""
        if status.lower() in ("filled", "complete", "completed") or filled_qty:
            filled += 1
        if order["side"] == "buy" and order["symbol"] in prices:
            entry_prices[order["symbol"]] = prices[order["symbol"]]
        print(f"{order['side'].upper()} {size} {order['symbol']} {coid} "
              f"status={status} filled_qty={filled_qty} ({order['reason']})")
        state["seq"] = seq
        save_state(state)  # persist counter after every accepted order

    state["seq"] = seq
    state["entry_prices"] = entry_prices
    state["stopped"] = stopped
    state["last_run"] = now.isoformat()
    if not args.dry_run:
        save_state(state)

    after = api("GET", "/v1/account", key)
    eq2 = float(after.get("equity") or equity)
    lmv = float(after.get("long_market_value") or 0)
    print(f"orders_placed={placed} fills_reported={filled} equity_after={eq2:.2f} "
          f"long_market_value={lmv:.2f} gross_after={lmv / eq2:.1%}" if eq2 else "done")
    pos2 = api("GET", "/v1/positions", key)
    for item in pos2.get("items", []):
        print(f"position {item.get('symbol')} qty={item.get('qty')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Membership payments: USDT on BNB Smart Chain (BEP20) only, to the owner's own address. Read-only on-chain checks;
the bot never holds keys or moves money.

Plans (owner-adjustable): "2weeks" and "monthly". Each has a regular price and an optional promo price; the
monthly plan launches at a promo (12.99 USDT, struck through from 28). Loyalty: after N consecutive paid periods
without a lapse, the next renewal (either plan) is cheaper by a fixed amount; the streak then starts again.

Auto-detection: tapping a plan opens a 30-minute invoice with a unique amount (price + 0.0001..0.0099 USDT tag,
e.g. 6.9937). A poller reads USDT Transfer logs to the owner's address (NodeReal eth_getLogs), needs >= 3
confirmations, matches the exact amount to an open invoice and grants the plan. Each transaction is used once.
Backup: the member pastes a tx hash; the receipt must show a USDT transfer to the address for at least the
cheapest plan price. Anything that can't be verified goes to the owner (Approve / Reject, or Assign / Ignore).

State, all under state["pay"]:
  inv:  {chat_id: {plan, units, amount, at, exp, price}}   at most one open invoice per user
  used: {tx_hash: {chat, at, plan, via}}                   every tx that granted access (never reused)
  unm:  {short_id: {tx, units, amount, from, block, at}}   unmatched incoming payments waiting for the owner
  last: last block scanned
"""
from __future__ import annotations

import os
import random
import re
import time

import aiohttp

USDT = "0x55d398326f99059ff775485246999027b3197955"
DECIMALS = 18
UNIT = 10 ** DECIMALS
TAG = 10 ** 14                      # 0.0001 USDT
TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
CONFIRMATIONS = 3
INVOICE_S = 30 * 60
GRACE_S = 15 * 60                   # a payment sent just before expiry still matches for 15 min
MAX_RANGE = 3000                    # blocks per eth_getLogs call
BACKFILL = 4800                     # first run / long gap: look back ~1 h (BSC ~0.75 s blocks)
DEFAULT_PLANS = {
    "2weeks": {"name": "2 Weeks", "days": 14, "price": 6.99, "promo": None},
    "monthly": {"name": "Monthly", "days": 30, "price": 28.0, "promo": 12.99, "best": True},
}
PLAN_ORDER = ("2weeks", "monthly")
HASH_RE = re.compile(r"^0x[0-9a-fA-F]{64}$")
ADDR_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")


def scan_url(tx: str) -> str:
    return f"https://bscscan.com/tx/{tx}"


# ---------- validation ----------

def valid_address(a: str) -> str | None:
    """0x + 40 hex -> lowercased address, else None. The zero address is refused."""
    a = (a or "").strip()
    if not ADDR_RE.match(a) or int(a[2:], 16) == 0:
        return None
    return a.lower()


def valid_hash(h: str) -> str | None:
    h = (h or "").strip()
    return h.lower() if HASH_RE.match(h) else None


def address(state) -> str:
    return valid_address(str(state.data.get("pay_addr") or "")) or ""


# ---------- plans & prices ----------

def p(state) -> dict:
    d = state.data.get("pay")
    if not isinstance(d, dict):
        d = {}
        state.data["pay"] = d
    for k in ("inv", "used", "unm"):
        d.setdefault(k, {})
    return d


def plans(state) -> dict:
    out = {k: dict(v) for k, v in DEFAULT_PLANS.items()}
    for k, ov in (state.data.get("plans") or {}).items():
        if k in out and isinstance(ov, dict):
            out[k].update({kk: ov[kk] for kk in ("price", "promo") if kk in ov})
    return out


def set_price(state, plan: str, usdt: float):
    _set(state, plan, "price", usdt)


def set_promo(state, plan: str, usdt: float | None):
    _set(state, plan, "promo", usdt)


def _set(state, plan, key, v):
    if plan not in DEFAULT_PLANS:
        raise ValueError("plan must be one of: " + ", ".join(PLAN_ORDER))
    if v is not None:
        v = round(float(v), 2)
        if not 0.5 <= v <= 10_000:
            raise ValueError("price must be between 0.5 and 10000 USDT")
    state.data.setdefault("plans", {}).setdefault(plan, {})[key] = v


def base_price(pl: dict) -> float:
    pr = pl.get("promo")
    return float(pr) if pr and float(pr) < float(pl["price"]) else float(pl["price"])


def loyalty(state) -> dict:
    d = dict({"off": 1.0, "after": 4, "on": True}, **(state.data.get("loyalty") or {}))
    return d


def loyal(state, sub: dict | None) -> bool:
    ly = loyalty(state)
    return bool(ly["on"] and sub and int(sub.get("streak") or 0) >= int(ly["after"]))


def price_for(state, plan: str, sub: dict | None = None) -> float:
    pl = plans(state)[plan]
    v = base_price(pl)
    if loyal(state, sub):
        v = max(0.5, v - float(loyalty(state)["off"]))
    return round(v, 2)


def usdt(v: float) -> str:
    s = f"{v:,.4f}".rstrip("0").rstrip(".")
    if "." in s and len(s.split(".")[1]) == 1:
        s += "0"
    return s


def plan_label(state, plan: str, sub: dict | None = None, html: bool = True) -> str:
    """'2 Weeks · 6.99 USDT' / 'Monthly · ~~28~~ 12.99 USDT, Launch price · Best value'."""
    pl = plans(state)[plan]
    now = price_for(state, plan, sub)
    promo = pl.get("promo") and float(pl["promo"]) < float(pl["price"])
    strike = (f"<s>{usdt(pl['price'])}</s> " if html else f"~{usdt(pl['price'])}~ ") if promo else ""
    per = "month" if plan == "monthly" else "2 weeks"
    extra = []
    if promo:
        extra.append("Launch price")
    if loyal(state, sub):
        extra.append(f"loyalty −{usdt(loyalty(state)['off'])}")
    if pl.get("best"):
        extra.append("Best value")
    return f"{pl['name']} · {strike}{usdt(now)} USDT / {per}" + (f" · {', '.join(extra)}" if extra else "")


def cheapest(state) -> float:
    return min(base_price(v) for v in plans(state).values())


def plan_for_amount(state, units: int, sub: dict | None = None, prefer: str | None = None) -> str | None:
    """Best plan an amount pays for (pasted-hash backup). The preferred plan (an open invoice) wins if it's paid."""
    order = ([prefer] if prefer in DEFAULT_PLANS else []) + sorted(
        PLAN_ORDER, key=lambda k: -price_for(state, k, sub))
    for k in order:
        if units >= to_units(price_for(state, k, sub)):
            return k
    return None


def to_units(v: float) -> int:
    return int(round(float(v) * 10_000)) * TAG


# ---------- invoices ----------

def open_invoice(state, chat_id, plan: str, sub: dict | None = None, now: float | None = None,
                 rng: random.Random | None = None) -> dict:
    """New unique-amount invoice for 30 minutes (replaces the user's previous one)."""
    now = now or time.time()
    rng = rng or random.SystemRandom()
    d = p(state)
    price = price_for(state, plan, sub)
    base = to_units(price)
    taken = {int(v["units"]) for k, v in d["inv"].items()
             if k != str(chat_id) and float(v["exp"]) + GRACE_S > now}
    free = [t for t in range(1, 100) if base + t * TAG not in taken]
    if not free:
        raise RuntimeError("too many open invoices at this price; try again in a few minutes")
    units = base + rng.choice(free) * TAG
    inv = {"plan": plan, "units": str(units), "amount": f"{units / UNIT:.4f}", "price": price,
           "at": now, "exp": now + INVOICE_S}
    d["inv"][str(chat_id)] = inv
    return inv


def invoice(state, chat_id, now: float | None = None, grace: bool = False) -> dict | None:
    inv = p(state)["inv"].get(str(chat_id))
    if not inv:
        return None
    if float(inv["exp"]) + (GRACE_S if grace else 0) <= (now or time.time()):
        return None
    return inv


def pending_any(state, now: float | None = None) -> bool:
    now = now or time.time()
    return any(float(v["exp"]) + GRACE_S > now for v in p(state)["inv"].values())


def prune(state, now: float | None = None):
    now = now or time.time()
    d = p(state)
    for k in [k for k, v in d["inv"].items() if float(v["exp"]) + 6 * 3600 < now]:
        d["inv"].pop(k, None)
    for k in [k for k, v in d["unm"].items() if float(v.get("at") or 0) + 14 * 86400 < now]:
        d["unm"].pop(k, None)


def used(state, tx: str) -> bool:
    return tx.lower() in p(state)["used"]


def mark_used(state, tx: str, chat_id, plan: str, via: str, now: float | None = None):
    p(state)["used"][tx.lower()] = {"chat": str(chat_id), "plan": plan, "via": via, "at": int(now or time.time())}


# ---------- on-chain parsing ----------

def _topic_addr(t: str) -> str:
    return "0x" + t[-40:].lower()


def transfers_from_logs(logs: list, to_addr: str) -> list[dict]:
    out = []
    for lg in logs or []:
        try:
            if str(lg.get("address", "")).lower() != USDT or lg.get("removed"):
                continue
            tp = lg.get("topics") or []
            if len(tp) < 3 or tp[0].lower() != TRANSFER or _topic_addr(tp[2]) != to_addr.lower():
                continue
            out.append({"tx": lg["transactionHash"].lower(), "units": int(lg["data"], 16),
                        "from": _topic_addr(tp[1]), "block": int(lg["blockNumber"], 16)})
        except (KeyError, TypeError, ValueError):
            continue
    return out


def match(state, transfers: list[dict], head: int, now: float | None = None) -> tuple[list, list]:
    """Pair confirmed transfers with open invoices by exact amount.
    Returns (grants [(chat_id, plan, transfer)], unmatched [transfer]). Used txs are skipped; invoices are closed."""
    now = now or time.time()
    d = p(state)
    grants, unmatched = [], []
    for t in sorted(transfers, key=lambda x: x["block"]):
        if head - t["block"] + 1 < CONFIRMATIONS or used(state, t["tx"]):
            continue
        if any(u.get("tx") == t["tx"] for u in d["unm"].values()):
            continue
        hit = next((k for k, v in d["inv"].items()
                    if int(v["units"]) == t["units"] and float(v["exp"]) + GRACE_S > now), None)
        if hit is None:
            unmatched.append(t)
            continue
        inv = d["inv"].pop(hit)
        grants.append((hit, inv["plan"], dict(t, loyal=bool(inv.get("loyal")))))
    return grants, unmatched


def add_unmatched(state, t: dict, now: float | None = None) -> str:
    d = p(state)
    sid = t["tx"][2:10]
    d["unm"][sid] = {"tx": t["tx"], "units": str(t["units"]), "amount": usdt(t["units"] / UNIT),
                     "from": t["from"], "block": t["block"], "at": now or time.time()}
    return sid


def check_receipt(receipt: dict | None, head: int, to_addr: str) -> tuple[int, str]:
    """(units paid to the address, '' ) or (0, reason) for a pasted tx hash."""
    if not receipt:
        return 0, "not found on BNB Smart Chain yet"
    if str(receipt.get("status", "0x1")) not in ("0x1", "1"):
        return 0, "that transaction failed on-chain"
    blk = int(receipt.get("blockNumber") or "0x0", 16)
    paid = sum(t["units"] for t in transfers_from_logs(receipt.get("logs") or [], to_addr))
    if paid <= 0:
        return 0, "no USDT (BEP20) transfer to the payment address in that transaction"
    if head - blk + 1 < CONFIRMATIONS:
        return 0, f"waiting for {CONFIRMATIONS} confirmations"
    return paid, ""


# ---------- RPC ----------

def rpc_url() -> str:
    u = os.environ.get("BSC_RPC_URL", "").strip()
    if u:
        return u
    k = os.environ.get("NODEREAL_API_KEY", "").strip()
    return f"https://bsc-mainnet.nodereal.io/v1/{k}" if k else ""


class Rpc:
    def __init__(self, url: str | None = None):
        self.url = url if url is not None else rpc_url()

    @property
    def enabled(self) -> bool:
        return bool(self.url)

    async def call(self, method: str, params: list):
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as s:
            async with s.post(self.url, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}) as r:
                d = await r.json(content_type=None)
        if d.get("error"):
            raise RuntimeError(str(d["error"].get("message") or d["error"])[:120])
        return d.get("result")

    async def head(self) -> int:
        return int(await self.call("eth_blockNumber", []), 16)

    async def receipt(self, tx: str):
        return await self.call("eth_getTransactionReceipt", [tx])

    async def logs(self, to_addr: str, frm: int, to: int) -> list:
        topic_to = "0x" + "0" * 24 + to_addr[2:].lower()
        return await self.call("eth_getLogs", [{"fromBlock": hex(frm), "toBlock": hex(to), "address": USDT,
                                                "topics": [TRANSFER, None, topic_to]}])


async def poll(state, rpc: Rpc, now: float | None = None) -> tuple[list, list]:
    """One poll: read new confirmed transfers to the address and match them. Advances state['pay']['last']."""
    addr = address(state)
    if not addr or not rpc.enabled:
        return [], []
    d = p(state)
    head = await rpc.head()
    safe = head - (CONFIRMATIONS - 1)
    last = int(d.get("last") or 0)
    frm = last + 1 if last and safe - last <= BACKFILL else safe - BACKFILL
    logs = []
    while frm <= safe:
        to = min(safe, frm + MAX_RANGE - 1)
        logs += await rpc.logs(addr, frm, to)
        frm = to + 1
    d["last"] = safe
    grants, unmatched = match(state, transfers_from_logs(logs, addr), head, now)
    prune(state, now)
    return grants, unmatched

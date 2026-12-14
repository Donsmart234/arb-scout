"""Membership checkout with Telegram Stars (currency XTR, empty provider_token), per
core.telegram.org/bots/payments-stars. Digital access only, so Stars is the only member-facing payment; the older
USDT (BEP20) flow stays in pay.py behind the owner toggle /usdt on|off (default off).

Flow: the member accepts the terms once, taps a plan -> sendInvoice (chat) or createInvoiceLink (Mini App,
WebApp.openInvoice). Every invoice carries a one-time payload "ax1:<nonce>" kept in state with the plan, the price
and the chat it was made for. pre_checkout_query is answered at once (no I/O) after checking payload, user,
currency, amount and terms. Days are granted ONLY on successful_payment, once per telegram_payment_charge_id
(idempotent). /refund <charge_id> calls refundStarPayment and takes the days back.

State, all under state["stars"]:
  plans:   {plan: {price, promo}}             owner overrides (Stars, whole numbers)
  loyalty: Stars off a renewal for loyal members (default 75)
  inv:     {nonce: {chat, plan, amount, days, loyal, at}}
  charges: {charge_id: {chat, plan, amount, days, at, payload, refunded_at?}}
"""
from __future__ import annotations

import secrets
import time

import pay

CURRENCY = "XTR"
PLAN_ORDER = ("2weeks", "monthly")
DEFAULT_PLANS = {
    "2weeks": {"name": "2 Weeks", "days": 14, "price": 540, "promo": None},
    # launch price 1000, struck through from 2160 (28 USDT at the 2-week Stars rate, like the USDT launch offer)
    "monthly": {"name": "Monthly", "days": 30, "price": 2160, "promo": 1000, "best": True},
}
DEFAULT_LOYALTY = 75
MIN_STARS, MAX_STARS = 1, 10_000
INVOICE_TTL_S = 48 * 3600
PREFIX = "ax1:"
TERMS = (
    "<b>Terms</b>\n"
    "• Information only, not financial advice. You decide every bet and place it yourself on your own accounts.\n"
    "• Not risk-free. Prices change, bets can be voided or limited, and you can lose money. Only stake what you "
    "can afford.\n"
    "• You are buying digital access to plays in this bot for the plan's days. It starts when the payment goes "
    "through and isn't transferable.\n"
    "• Refunds and payment problems: use /paysupport. Refunds are paid back in Stars.\n"
    "• You must be 18+ and allowed to bet where you live."
)
TERMS_PLAIN = TERMS.replace("<b>", "").replace("</b>", "")


def st(state) -> dict:
    d = state.data.get("stars")
    if not isinstance(d, dict):
        d = {}
        state.data["stars"] = d
    for k in ("inv", "charges", "plans"):
        if not isinstance(d.get(k), dict):
            d[k] = {}
    return d


def usdt_on(state) -> bool:
    return bool(state.data.get("usdt_on", False))


# ---------- plans & prices ----------

def plans(state) -> dict:
    out = {k: dict(v) for k, v in DEFAULT_PLANS.items()}
    for k, ov in st(state)["plans"].items():
        if k in out and isinstance(ov, dict):
            out[k].update({kk: ov[kk] for kk in ("price", "promo") if kk in ov})
    return out


def _check(plan: str, v):
    if plan not in DEFAULT_PLANS:
        raise ValueError("plan must be 2weeks or monthly")
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise ValueError("Stars must be a whole number") from None
    if f != int(f):
        raise ValueError("Stars must be a whole number")
    if not MIN_STARS <= int(f) <= MAX_STARS:
        raise ValueError(f"Stars must be {MIN_STARS} to {MAX_STARS}")
    return int(f)


def set_price(state, plan: str, v):
    if v is None:
        raise ValueError("give a price in Stars")
    v = _check(plan, v)
    st(state)["plans"].setdefault(plan, {})["price"] = v


def set_promo(state, plan: str, v):
    v = _check(plan, v)
    st(state)["plans"].setdefault(plan, {})["promo"] = v


def has_promo(pl: dict) -> bool:
    return bool(pl.get("promo") and int(pl["promo"]) < int(pl["price"]))


def base_price(pl: dict) -> int:
    return int(pl["promo"]) if has_promo(pl) else int(pl["price"])


def loyalty_off(state) -> int:
    v = st(state).get("loyalty")
    return int(v) if isinstance(v, (int, float)) and v >= 0 else DEFAULT_LOYALTY


def set_loyalty(state, v):
    f = float(v)
    if f != int(f) or not 0 <= f <= 5000:
        raise ValueError("loyalty must be 0 to 5000 Stars")
    st(state)["loyalty"] = int(f)


def price_for(state, plan: str, sub: dict | None = None) -> int:
    v = base_price(plans(state)[plan])
    if pay.loyal(state, sub) and loyalty_off(state) > 0:
        v = max(MIN_STARS, v - loyalty_off(state))
    return int(v)


def cheapest(state) -> int:
    return min(base_price(v) for v in plans(state).values())


def stars(n) -> str:
    return f"{int(n):,} Stars"


def plan_label(state, plan: str, sub: dict | None = None, html: bool = True) -> str:
    """'2 Weeks · 540 Stars / 2 weeks' / 'Monthly · <s>2,160</s> 1,000 Stars / month · Launch price · Best value'."""
    pl = plans(state)[plan]
    now = price_for(state, plan, sub)
    promo = has_promo(pl)
    strike = ((f"<s>{int(pl['price']):,}</s> " if html else f"~{int(pl['price']):,}~ ") if promo else "")
    per = "month" if plan == "monthly" else "2 weeks"
    extra = []
    if promo:
        extra.append("Launch price")
    if pay.loyal(state, sub) and loyalty_off(state) > 0:
        extra.append(f"loyalty −{loyalty_off(state)}")
    if pl.get("best"):
        extra.append("Best value")
    return f"{pl['name']} · {strike}{stars(now)} / {per}" + (f" · {', '.join(extra)}" if extra else "")


def button_label(state, plan: str, sub: dict | None = None) -> str:
    pl = plans(state)[plan]
    now = price_for(state, plan, sub)
    was = f" (was {int(pl['price']):,})" if has_promo(pl) else ""
    return f"{pl['name']} · {stars(now)}{was}" + (" · Best value" if pl.get("best") else "")


def plans_json(state, sub: dict | None = None) -> list[dict]:
    out = []
    for k in PLAN_ORDER:
        pl = plans(state)[k]
        out.append({"key": k, "name": pl["name"], "days": pl["days"], "price": f"{price_for(state, k, sub):,}",
                    "list": f"{int(pl['price']):,}" if has_promo(pl) else None, "promo": has_promo(pl),
                    "best": bool(pl.get("best")), "per": "month" if k == "monthly" else "2 weeks"})
    return out


# ---------- terms ----------

def accepted(sub: dict | None) -> bool:
    return bool(sub and sub.get("terms_at"))


def accept(sub: dict, now: float | None = None):
    sub["terms_at"] = int(now or time.time())


# ---------- invoices ----------

def prune(state, now: float | None = None):
    now = now or time.time()
    inv = st(state)["inv"]
    for k in [k for k, v in inv.items() if now - float(v.get("at") or 0) > INVOICE_TTL_S]:
        inv.pop(k, None)


def new_invoice(state, chat_id, plan: str, sub: dict | None = None, now: float | None = None) -> dict:
    """Make the one-time invoice record. Returns {payload, title, description, label, amount, ...}."""
    if plan not in DEFAULT_PLANS:
        raise ValueError("unknown plan")
    now = now or time.time()
    prune(state, now)
    pl = plans(state)[plan]
    amount = price_for(state, plan, sub)
    nonce = secrets.token_hex(8)
    st(state)["inv"][nonce] = {"chat": str(chat_id), "plan": plan, "amount": amount, "days": int(pl["days"]),
                               "loyal": pay.loyal(state, sub), "at": now}
    return {"payload": PREFIX + nonce, "plan": plan, "amount": amount, "days": int(pl["days"]),
            "title": f"{pl['name']} membership"[:32],
            "description": (f"{pl['days']} days of access to every play in this bot. Digital access, starts as "
                            "soon as the payment goes through. Not financial advice; see /terms.")[:255],
            "label": f"{pl['name']} · {pl['days']} days"}


def invoice_for(state, payload: str) -> dict | None:
    if not isinstance(payload, str) or not payload.startswith(PREFIX):
        return None
    return st(state)["inv"].get(payload[len(PREFIX):])


def check_precheckout(state, user_id, payload: str, currency: str, total, sub: dict | None,
                      now: float | None = None) -> str:
    """'' when the payment may go ahead, else the reason shown to the user. No I/O: it must answer within 10 s."""
    now = now or time.time()
    inv = invoice_for(state, payload)
    if inv is None:
        return "This invoice is no longer valid. Open Subscribe again for a fresh one."
    if now - float(inv.get("at") or 0) > INVOICE_TTL_S:
        return "This invoice has expired. Open Subscribe again for a fresh one."
    if str(user_id) != str(inv.get("chat")):
        return "This invoice was made for another account."
    if inv.get("plan") not in DEFAULT_PLANS:
        return "Unknown plan. Open Subscribe again."
    if currency != CURRENCY:
        return "Only Telegram Stars are accepted."
    try:
        if int(total) != int(inv["amount"]):
            return "The price changed. Open Subscribe again for the current price."
    except (TypeError, ValueError):
        return "Invalid amount."
    if not accepted(sub):
        return "Please accept the terms first (/terms)."
    return ""


def record_charge(state, charge_id: str, chat_id, payload: str, amount: int, now: float | None = None):
    """Store a successful payment once. Returns (entry, is_new). The caller grants days only when is_new."""
    charges = st(state)["charges"]
    cid = str(charge_id or "")
    if not cid:
        raise ValueError("missing charge id")
    if cid in charges:
        return charges[cid], False
    inv = invoice_for(state, payload) or {}
    plan = inv.get("plan")
    if plan not in DEFAULT_PLANS:   # payload lost (old invoice): fall back on the plan the amount pays for
        plan = next((k for k in sorted(PLAN_ORDER, key=lambda k: -base_price(plans(state)[k]))
                     if int(amount) >= price_for(state, k)), "2weeks")
    e = {"chat": str(chat_id), "plan": plan, "amount": int(amount),
         "days": int(inv.get("days") or plans(state)[plan]["days"]), "loyal": bool(inv.get("loyal")),
         "at": int(now or time.time()), "payload": str(payload)[:64]}
    charges[cid] = e
    if inv:
        st(state)["inv"].pop(payload[len(PREFIX):], None)
    return e, True


def find_charge(state, charge_id: str) -> dict | None:
    return st(state)["charges"].get(str(charge_id or "").strip())


def revoke_days(sub: dict, days: float, now: float | None = None) -> float:
    """Take a refunded plan's days back; access never ends up later than it was, nor before now."""
    now = now or time.time()
    until = float(sub.get("until") or 0) - float(days) * 86400
    sub["until"] = max(until, now) if until > now else now
    return sub["until"]


def mark_refunded(state, charge_id: str, now: float | None = None) -> dict:
    e = find_charge(state, charge_id)
    if e is None:
        raise ValueError("unknown charge id")
    if e.get("refunded_at"):
        raise ValueError("already refunded")
    e["refunded_at"] = int(now or time.time())
    return e


def revenue(state, days: int, now: float | None = None) -> int:
    now = now or time.time()
    return sum(int(v.get("amount") or 0) for v in st(state)["charges"].values()
               if not v.get("refunded_at") and now - float(v.get("at") or 0) <= days * 86400)


def recent(state, n: int = 8) -> list:
    return sorted(st(state)["charges"].items(), key=lambda kv: -float(kv[1].get("at") or 0))[:n]


def support_text(brand: str) -> str:
    return (f"<b>Payment help</b>\n"
            f"Problem with a payment, a missing day of access, or want a refund? Write it here in one message, "
            f"starting with /paysupport, e.g. <code>/paysupport paid for Monthly but no access</code>. "
            f"It goes straight to the {brand} team, who reply in this chat.\n\n"
            "Stars payments can be refunded to your Telegram balance. Payment help is only for purchases made "
            "in this bot; Telegram support can't help with them.")

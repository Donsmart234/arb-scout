"""Referrals: every user has a link t.me/<bot>?start=ref_<CODE>, CODE being a random 8-character code (no 0/O/1/I)
made on first request and stable afterwards; Telegram ids never appear in links. Old ref_<chat_id> links still resolve. A referral counts only when the referred user's
FIRST payment is approved by the owner (the Approve button, not /grant). The referrer's balance then grows by
REF_REWARD_NGN, once per referred user, ever. Users can ask to withdraw their balance in naira (bank) or dollars
(USDT); the owner sends the money manually and marks the request paid. The bot never moves money.

Everything lives in state["refs"] so it persists with the rest of the state:
  by:      {referred_id: referrer_id}            set once, on a new user's first /start
  rewarded:{referred_id: ts}                     one reward per referred user, ever
  users:   {referrer_id: {earned, paid, count}}
  wd:      {chat_id: pending withdrawal request}  at most one per user
  log:     [payout records]                      last 200
  codes:   {CODE: chat_id}   code_of: {chat_id: CODE}
Withdrawals are allowed only while the user's membership is active; a lapsed member keeps the balance.
"""
from __future__ import annotations

import secrets
import time
from urllib.parse import quote

import config
import fmt
import fx

MAX_LOG = 200
NETWORKS = ("TRC20", "BEP20")


def reward() -> float:
    return float(config.REF_REWARD_NGN)


def min_withdraw() -> float:
    return float(config.REF_MIN_WITHDRAW_NGN)


def usd_rate() -> float:
    """Naira per dollar: the fx module's live rate when it has one, else USD_NGN_RATE (default 1500)."""
    r = fx._cache.get("rate")
    return float(r) if r else float(config.USD_NGN_RATE)


def to_usd(ngn: float) -> float:
    return round(ngn / usd_rate(), 2)


def pitch() -> str:
    return f"Earn {fmt.naira(reward())} for every friend who subscribes."


def refs(state) -> dict:
    d = state.data.get("refs")
    if not isinstance(d, dict):
        d = {}
        state.data["refs"] = d
    for k in ("by", "rewarded", "users", "wd", "codes", "code_of"):
        d.setdefault(k, {})
    d.setdefault("log", [])
    return d


def acct(state, chat_id) -> dict:
    return refs(state)["users"].setdefault(str(chat_id), {"earned": 0.0, "paid": 0.0, "count": 0})


def balance(state, chat_id) -> float:
    a = refs(state)["users"].get(str(chat_id)) or {}
    return round(float(a.get("earned") or 0) - float(a.get("paid") or 0), 2)


CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # no 0/O/1/I
CODE_LEN = 8


def code_for(state, chat_id) -> str:
    """The user's referral code: random, unique, generated once and kept."""
    r = refs(state)
    cid = str(chat_id)
    c = r["code_of"].get(cid)
    if c:
        return c
    while True:
        c = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))
        if c not in r["codes"]:
            break
    r["codes"][c] = cid
    r["code_of"][cid] = c
    return c


def link(bot_username: str, code: str) -> str:
    u = (bot_username or "").lstrip("@")
    return f"https://t.me/{u}?start=ref_{code}" if u and code else ""


def share_url(ref_link: str) -> str:
    text = f"Sharp sports edges, delivered. Join me on {config.BRAND}."
    return f"https://t.me/share/url?url={quote(ref_link, safe='')}&text={quote(text, safe='')}"


def parse_payload(args, state=None) -> int | None:
    """ref_<CODE> -> the code's owner; legacy ref_<chat_id> still resolves (never shown any more)."""
    a = (args or [""])[0] if args else ""
    if not a.startswith("ref_"):
        return None
    v = a[4:]
    if state is not None and v.upper() in refs(state)["codes"]:
        return int(refs(state)["codes"][v.upper()])
    return int(v) if v.lstrip("-").isdigit() else None


def record_referral(state, new_id, referrer_id, is_new: bool) -> bool:
    """Called on /start ref_<id>. Only a NEW user (never seen before), never self, never the owner, and only once."""
    if referrer_id is None or not is_new:
        return False
    new_id, referrer_id = int(new_id), int(referrer_id)
    if new_id == referrer_id or (state.owner is not None and int(state.owner) in (new_id, referrer_id)):
        return False
    by = refs(state)["by"]
    if str(new_id) in by:
        return False
    by[str(new_id)] = str(referrer_id)
    return True


def on_payment_approved(state, paid_id, first_payment: bool, now: float | None = None):
    """Called when the owner taps Approve. Returns (referrer_id, new_balance) if a reward was added, else None."""
    r = refs(state)
    pid = str(paid_id)
    ref = r["by"].get(pid)
    if not ref or not first_payment or pid in r["rewarded"]:
        return None
    r["rewarded"][pid] = now or time.time()
    a = acct(state, ref)
    a["earned"] = round(float(a.get("earned") or 0) + reward(), 2)
    a["count"] = int(a.get("count") or 0) + 1
    return ref, balance(state, ref)


def payout(state, chat_id, amount: float | None = None, how: str = "manual", now: float | None = None):
    """Owner marks money as sent. Lowers the balance. Returns (amount, new_balance) or raises ValueError."""
    bal = balance(state, chat_id)
    amt = bal if amount is None else round(float(amount), 2)
    if amt <= 0 or bal <= 0:
        raise ValueError("nothing owed")
    if amt > bal + 0.001:
        raise ValueError(f"more than the balance ({fmt.naira(bal)})")
    a = acct(state, chat_id)
    a["paid"] = round(float(a.get("paid") or 0) + amt, 2)
    log = refs(state)["log"]
    log.append({"id": str(chat_id), "ngn": amt, "how": how, "at": int(now or time.time())})
    del log[:-MAX_LOG]
    return amt, balance(state, chat_id)


# ---------- withdrawals ----------

def pending(state, chat_id) -> dict | None:
    return refs(state)["wd"].get(str(chat_id))


def can_withdraw(state, chat_id, active: bool = True) -> str:
    """'' when allowed, else the reason. Only active members can withdraw; the balance is kept while lapsed."""
    if not active:
        bal = balance(state, chat_id)
        return (f"Renew to unlock {fmt.naira(bal)}. Withdrawals are open while your membership is active; "
                "your balance is kept in the meantime.")
    if pending(state, chat_id):
        return "You already have a withdrawal request waiting. You'll get a message here once it's handled."
    bal = balance(state, chat_id)
    if bal < min_withdraw():
        return (f"Your balance is {fmt.naira(bal)}. The minimum withdrawal is {fmt.naira(min_withdraw())}. "
                + pitch())
    return ""


def valid_bank(text: str):
    """'Bank, account number, account name' -> dict or None."""
    parts = [p.strip() for p in (text or "").replace("\n", ",").split(",") if p.strip()]
    if len(parts) < 3:
        return None
    bank, num, name = parts[0], parts[1].replace(" ", ""), ", ".join(parts[2:])
    if not (num.isdigit() and len(num) == 10) or len(bank) > 60 or len(name) > 80:
        return None
    return {"bank": bank[:60], "account": num, "name": name[:80]}


def valid_address(network: str, addr: str) -> str | None:
    a = (addr or "").strip()
    if network == "TRC20" and a.startswith("T") and len(a) == 34 and a.isalnum():
        return a
    if network == "BEP20" and a.startswith("0x") and len(a) == 42:
        try:
            int(a[2:], 16)
            return a
        except ValueError:
            return None
    return None


def details_text(req: dict) -> str:
    if req["method"] == "ngn":
        return f"Bank transfer · {req['bank']} · {req['account']} · {req['name']}"
    return f"USDT ({req['network']}) · {req['address']}"


def make_request(state, chat_id, method: str, details: dict, now: float | None = None, active: bool = True) -> dict:
    why = can_withdraw(state, chat_id, active)
    if why:
        raise ValueError(why)
    amt = balance(state, chat_id)
    req = {"ngn": amt, "usd": to_usd(amt), "rate": round(usd_rate(), 2), "method": method,
           "at": int(now or time.time()), **details}
    refs(state)["wd"][str(chat_id)] = req
    return req


def approve(state, chat_id, now: float | None = None) -> dict:
    """Owner approved the request (money not sent yet). Marks it; Mark paid still has to follow."""
    req = pending(state, chat_id)
    if not req:
        raise ValueError("no pending request")
    if req.get("approved_at"):
        raise ValueError("already approved")
    req["approved_at"] = int(now or time.time())
    return req


def mark_paid(state, chat_id, now: float | None = None):
    """Owner tapped Mark paid. Returns (request, new_balance) or raises ValueError."""
    req = pending(state, chat_id)
    if not req:
        raise ValueError("no pending request")
    amt = min(float(req["ngn"]), balance(state, chat_id))
    payout(state, chat_id, amt, how=req["method"], now=now)
    refs(state)["wd"].pop(str(chat_id), None)
    return req, balance(state, chat_id)


def reject(state, chat_id) -> dict:
    req = refs(state)["wd"].pop(str(chat_id), None)
    if not req:
        raise ValueError("no pending request")
    return req


def owed(state) -> list:
    """[(chat_id, account, balance)] with a balance above zero, biggest first."""
    out = [(k, v, balance(state, k)) for k, v in refs(state)["users"].items()]
    return sorted([x for x in out if x[2] > 0], key=lambda x: -x[2])

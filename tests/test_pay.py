import asyncio
import random
import time
import types

import admin
import members
import pay
import plays
import refs
import subs
from state import State
from test_bot_flow import FakeBot, FakeScanner
from test_subs import Q, ctx, upd

ADDR = "0x" + "ab" * 20
NOW = 1_800_000_000.0


def topic(a):
    return "0x" + "0" * 24 + a[2:]


def log(tx, units, block, to=ADDR, frm="0x" + "11" * 20, token=pay.USDT):
    return {"address": token, "topics": [pay.TRANSFER, topic(frm), topic(to)], "data": hex(units),
            "transactionHash": tx, "blockNumber": hex(block)}


class FakeRpc:
    enabled = True

    def __init__(self, head=1000, logs=(), receipts=None):
        self.h, self._logs, self.receipts = head, list(logs), receipts or {}

    async def head(self):
        return self.h

    async def logs(self, to_addr, frm, to):
        return [lg for lg in self._logs if frm <= int(lg["blockNumber"], 16) <= to]

    async def receipt(self, tx):
        return self.receipts.get(tx)


def setup():
    b, st = FakeBot(), State()
    st.owner = 42
    st["pay_addr"] = ADDR
    st.data["usdt_on"] = True   # USDT checkout is behind the owner toggle (default off)
    return b, st


def tx(n):
    return "0x" + f"{n:064x}"


# ---------- validation & plans ----------

def test_address_validation():
    assert pay.valid_address(ADDR.upper().replace("0X", "0x")) == ADDR
    for bad in ("", "0x123", "ab" * 21, "0x" + "g" * 40, "0x" + "0" * 40, "0x" + "ab" * 20 + "a", "T" + "a" * 33):
        assert pay.valid_address(bad) is None
    assert pay.valid_hash(tx(5)) and not pay.valid_hash("0x123")


def test_plans_prices_promo_and_labels():
    st = State()
    assert pay.price_for(st, "2weeks") == 6.99 and pay.price_for(st, "monthly") == 12.99
    lab = pay.plan_label(st, "monthly")
    assert "<s>28</s> 12.99 USDT / month" in lab and "Launch price" in lab and "Best value" in lab
    assert "<s>" not in pay.plan_label(st, "2weeks") and "6.99 USDT / 2 weeks" in pay.plan_label(st, "2weeks")
    pay.set_promo(st, "monthly", None)
    assert pay.price_for(st, "monthly") == 28 and "<s>" not in pay.plan_label(st, "monthly")
    pay.set_price(st, "2weeks", 5.5)
    assert pay.price_for(st, "2weeks") == 5.5
    try:
        pay.set_price(st, "weekly", 7)
        raise AssertionError("weekly plan is gone")
    except ValueError:
        pass


def test_loyalty_discount_after_four_paid_periods():
    async def run():
        b, st = setup()
        for i in range(4):                         # four renewals in a row, never lapsing
            await subs.paid(b, st, 7, "2weeks", tx=tx(100 + i), units=pay.to_units(6.99), now=NOW + i)
        s = subs.rec(st, 7)
        assert s["streak"] == 4 and pay.loyal(st, s)
        assert pay.price_for(st, "2weeks", s) == 5.99 and pay.price_for(st, "monthly", s) == 11.99
        await subs.paid(b, st, 7, "monthly", tx=tx(200), units=pay.to_units(11.99), now=NOW + 10)
        assert s["streak"] == 0 and pay.price_for(st, "monthly", s) == 12.99   # streak starts again
        st.data["loyalty"] = {"on": False}
        s["streak"] = 9
        assert pay.price_for(st, "2weeks", s) == 6.99
    asyncio.run(run())


def test_lapse_resets_loyalty_streak():
    async def run():
        b, st = setup()
        await subs.paid(b, st, 7, "2weeks", now=NOW)
        await subs.paid(b, st, 7, "2weeks", now=NOW + 1)
        assert subs.rec(st, 7)["streak"] == 2
        await subs.paid(b, st, 7, "2weeks", now=NOW + 60 * 86400)              # lapsed in between
        assert subs.rec(st, 7)["streak"] == 1
    asyncio.run(run())


# ---------- invoices & matching ----------

def test_invoice_unique_amounts_per_plan():
    st = State()
    rng = random.Random(1)
    seen = set()
    for uid in range(1, 60):
        inv = pay.open_invoice(st, uid, "2weeks", now=NOW, rng=rng)
        assert inv["amount"].startswith("6.99") and len(inv["amount"]) == 6 and inv["units"] not in seen
        seen.add(inv["units"])
    m = pay.open_invoice(st, 999, "monthly", now=NOW, rng=rng)
    assert m["amount"].startswith("12.99") and float(m["exp"]) == NOW + 30 * 60


def test_auto_match_grants_plan_once_with_confirmations():
    async def run():
        b, st = setup()
        refs.refs(st)["by"]["7"] = "5"
        inv = pay.open_invoice(st, 7, "monthly", now=NOW)
        u = int(inv["units"])
        rpc = FakeRpc(head=1000, logs=[log(tx(1), u, 999)])          # only 2 confirmations
        st.data["pay"]["last"] = 990
        r = await subs.process_poll(b, st, rpc, now=NOW + 60)
        assert r == {"granted": 0, "unmatched": 0} and not subs.active(st, 7, NOW + 60)
        rpc.h = 1001                                                  # 3 confirmations now
        st.data["pay"]["last"] = 990
        r = await subs.process_poll(b, st, rpc, now=NOW + 90)
        assert r["granted"] == 1
        s = subs.rec(st, 7)
        assert abs(s["until"] - (NOW + 90 + 30 * 86400)) < 1 and pay.used(st, tx(1))
        assert any("Payment confirmed" in t for t in b.sent) and any("New payment" in t for t in b.sent)
        assert refs.balance(st, 5) > 0                                # referral reward like an approval
        st.data["pay"]["last"] = 990                                  # same log seen again: never used twice
        pay.open_invoice(st, 8, "monthly", now=NOW + 100)
        st.data["pay"]["inv"]["8"]["units"] = str(u)
        r = await subs.process_poll(b, st, rpc, now=NOW + 120)
        assert r == {"granted": 0, "unmatched": 0} and not subs.active(st, 8, NOW + 120)
    asyncio.run(run())


def test_expired_invoice_does_not_match_and_goes_to_owner():
    async def run():
        b, st = setup()
        inv = pay.open_invoice(st, 7, "2weeks", now=NOW)
        late = NOW + pay.INVOICE_S + pay.GRACE_S + 5
        rpc = FakeRpc(head=1000, logs=[log(tx(2), int(inv["units"]), 990)])
        st.data["pay"]["last"] = 980
        r = await subs.process_poll(b, st, rpc, now=late)
        assert r == {"granted": 0, "unmatched": 1} and not subs.active(st, 7, late)
        card = next(t for t in b.sent if "Unmatched USDT payment" in t)
        assert "bscscan.com/tx/" in card
        sid = next(iter(st.data["pay"]["unm"]))
        # a new tap gives a new invoice; the owner can still assign the old payment
        until = await subs.assign(b, st, sid, 7)
        assert until > time.time() + 13 * 86400 and pay.used(st, tx(2)) and not st.data["pay"]["unm"]
    asyncio.run(run())


def test_grace_window_still_matches_just_after_expiry():
    st = State()
    st["pay_addr"] = ADDR
    st.data["usdt_on"] = True   # USDT checkout is behind the owner toggle (default off)
    inv = pay.open_invoice(st, 7, "2weeks", now=NOW)
    g, u = pay.match(st, [{"tx": tx(3), "units": int(inv["units"]), "from": "0x", "block": 10}], head=20,
                     now=NOW + pay.INVOICE_S + 60)
    assert len(g) == 1 and not u


def test_other_token_or_address_ignored():
    logs = [log(tx(4), 7 * pay.UNIT, 5, token="0x" + "cd" * 20), log(tx(5), 7 * pay.UNIT, 5, to="0x" + "ef" * 20)]
    assert pay.transfers_from_logs(logs, ADDR) == []


# ---------- pasted hash backup ----------

def receipt(tx_, units, block=990):
    return {"status": "0x1", "blockNumber": hex(block), "logs": [log(tx_, units, block)]}


def test_pasted_hash_grants_refuses_reuse_and_underpaid():
    async def run():
        b, st = setup()
        rpc = FakeRpc(head=1000, receipts={tx(10): receipt(tx(10), pay.to_units(6.99)),
                                           tx(11): receipt(tx(11), pay.to_units(5.0)),
                                           tx(12): receipt(tx(12), pay.to_units(13.5))})
        assert await subs.handle_hash(b, st, 7, tx(10), rpc) == "granted"
        assert abs(subs.rec(st, 7)["until"] - time.time() - 14 * 86400) < 5
        assert await subs.handle_hash(b, st, 8, tx(10), rpc) == "reused"
        assert not subs.active(st, 8) and "already been used" in b.sent[-1]
        assert await subs.handle_hash(b, st, 9, tx(11), rpc) == "underpaid"
        assert not subs.active(st, 9) and "below the cheapest plan" in b.sent[-1]
        assert await subs.handle_hash(b, st, 9, tx(12), rpc) == "granted"      # 13.5 pays for Monthly
        assert subs.rec(st, 9)["until"] - time.time() > 29 * 86400
    asyncio.run(run())


def test_pasted_hash_without_rpc_goes_to_owner_then_approve_once():
    async def run():
        b, st = setup()
        sc = FakeScanner()
        assert await subs.handle_hash(b, st, 7, tx(20), types.SimpleNamespace(enabled=False)) == "owner"
        card = b.sent[-1]
        assert "Payment to check" in card and "bscscan.com/tx/" + tx(20) in card
        await subs.on_button(upd(Q("s:ok:7:monthly", 7, b), 7), ctx(b, st, sc), st, sc)   # member can't approve
        assert not subs.active(st, 7)
        q = Q("s:ok:7:monthly", 42, b)
        await subs.on_button(upd(q, 42), ctx(b, st, sc), st, sc)
        assert subs.active(st, 7) and pay.used(st, tx(20)) and "Approved" in q.edited[-1]
    asyncio.run(run())


# ---------- referral codes & cash ----------

def test_referral_codes_unique_random_stable_and_no_ids():
    st = State()
    codes = {refs.code_for(st, uid) for uid in range(1000, 1600)}
    assert len(codes) == 600
    for c in codes:
        assert len(c) == 8 and set(c) <= set(refs.CODE_ALPHABET) and not set(c) & set("0O1I")
    c = refs.code_for(st, 1234)
    assert refs.code_for(st, 1234) == c
    assert refs.parse_payload([f"ref_{c}"], st) == 1234
    assert refs.parse_payload([f"ref_{c.lower()}"], st) == 1234
    assert refs.parse_payload(["ref_1234"], st) == 1234           # old links still resolve
    text, kb = subs.ref_view(st, 1234, "ArbixBot")
    blob = text + str([[getattr(x, "url", "") for x in r] for r in kb.inline_keyboard])
    assert "1234" not in blob and f"ref_{c}" in text


def test_withdraw_only_while_active_and_balance_kept():
    st = State()
    st.owner = 42
    refs.acct(st, 5)["earned"] = 2000
    subs.rec(st, 5)["until"] = time.time() - 10
    why = refs.can_withdraw(st, 5, subs.active(st, 5))
    assert "Renew to unlock ₦2,000" in why
    text, kb = subs.ref_view(st, 5, "ArbixBot")
    assert "Renew to unlock ₦2,000" in text and "membership is active" in text
    assert refs.balance(st, 5) == 2000
    subs.rec(st, 5)["until"] = time.time() + 86400
    assert refs.can_withdraw(st, 5, subs.active(st, 5)) == ""


# ---------- nudges & tracker ----------

def published(st, key, title, start, at):
    plays.book(st)[key] = {"status": "published", "at": at, "title": title, "sport": "football", "start": start}


def test_lapse_nudges_count_only_until_settled_then_profit_and_stop():
    async def run():
        b, st = setup()
        s = subs.rec(st, 7)
        s["until"] = NOW
        published(st, "k1", "A vs B", "2026-12-20T15:00:00+00:00", NOW + 3600)
        published(st, "k2", "C vs D", "2026-12-21T15:00:00+00:00", NOW + 7200)
        assert await members.nudge_tick(b, st, NOW - 10) == 0 or "While you were away" not in "".join(b.sent)
        await members.nudge_tick(b, st, NOW + 8000)                     # lapse nudge
        t = b.sent[-1]
        assert "2 plays published" in t and "₦" not in t.split("published")[1].split(".")[0]
        st["bets"] = [{"title": "A vs B", "start": "2026-12-20T15:00:00+00:00", "status": "settled",
                       "profit": 194, "total_ngn": 10000}]
        n0 = len(b.sent)
        await members.nudge_tick(b, st, NOW + 9000)                     # same stage: not again
        assert len(b.sent) == n0
        await members.nudge_tick(b, st, NOW + 3 * 86400 + 60)           # day 3
        assert "about <b>+₦194</b> on a ₦10,000 bankroll" in b.sent[-1] and "1 settled result" in b.sent[-1]
        await members.nudge_tick(b, st, NOW + 7 * 86400 + 60)           # day 7, the last one
        n1 = len(b.sent)
        for d in (8, 10, 20):
            await members.nudge_tick(b, st, NOW + d * 86400)
        assert len(b.sent) == n1 == n0 + 2
        s2 = subs.rec(st, 8)
        s2["until"], s2["nudge_off"] = NOW, True
        await members.nudge_tick(b, st, NOW + 8000)
        assert len(b.sent) == n1
    asyncio.run(run())


def test_tracker_stats_from_settled_results():
    st = State()
    d1 = types.SimpleNamespace(key="k1", title="A vs B", start_utc=None)
    d2 = types.SimpleNamespace(key="k2", title="C vs D", start_utc=None)
    members.mark_placed(st, 7, d1, stake=20000, now=NOW)
    members.mark_placed(st, 7, d2, stake=10000, now=NOW + 1)
    st["bets"] = [{"title": "A vs B", "start": None, "status": "settled", "profit": 200, "total_ngn": 10000}]
    s = members.stats(st, 7)
    assert s == {"plays": 2, "settled": 1, "open": 1, "staked": 30000, "settled_staked": 20000, "profit": 400,
                 "roi": 2.0, "streak": 1}
    t = members.stats_text(st, 7)
    assert "+₦400" in t and "+2.0%" in t and "settled" in t


# ---------- admin ----------

def test_admin_button_owner_only_and_callbacks_refused():
    async def run():
        b, st = setup()
        sc = FakeScanner()
        subs.rec(st, 7)
        text, kb = subs.home_view(st, sc, 7)
        assert not any(getattr(x, "callback_data", "") and x.callback_data.startswith("a:")
                       for r in kb.inline_keyboard for x in r)
        shown = []

        async def show(*a):
            shown.append(a)
        for data in ("a:home", "a:pay", "a:ask:addr", "a:promo_off", "a:book:Stake"):
            q = Q(data, 7, b)
            ok = await admin.on_button(upd(q, 7), ctx(b, st, sc), st, sc, show)
            assert ok is False and q.answers[-1][0] == "Not allowed."
        assert not shown and pay.price_for(st, "monthly") == 12.99 and not st.data.get("books_off")
        q = Q("a:price", 42, b)
        assert await admin.on_button(upd(q, 42), ctx(b, st, sc), st, sc, show)
        assert "Pricing" in shown[-1][2]
        msg = await admin.apply_value(b, st, "addr", "0x" + "cd" * 20)
        assert "saved" in msg and pay.address(st) == "0x" + "cd" * 20
    asyncio.run(run())

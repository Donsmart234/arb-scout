"""Telegram Stars checkout: pricing, terms gate, pre-checkout validation, idempotent successful_payment, refunds,
owner commands and the USDT toggle."""
import asyncio
import time
import types

import bot
import refs
import stars
import subs
from state import State
from test_bot_flow import FakeBot, FakeScanner
from test_subs import Q, ctx, upd

MEMBER, OWNER, FRIEND = 7, 42, 9


class StarBot(FakeBot):
    def __init__(self, refund_ok=True):
        super().__init__()
        self.invoices, self.links, self.refunds = [], [], []
        self.refund_ok = refund_ok

    async def send_invoice(self, **kw):
        self.invoices.append(kw)

    async def create_invoice_link(self, **kw):
        self.links.append(kw)
        return "https://t.me/$abc"

    async def refund_star_payment(self, user_id, telegram_payment_charge_id):
        self.refunds.append((user_id, telegram_payment_charge_id))
        if not self.refund_ok:
            raise RuntimeError("CHARGE_ALREADY_REFUNDED")
        return True


def fresh():
    st = State()
    st.owner = OWNER
    return st


def accepted_member(st, chat=MEMBER):
    s = subs.rec(st, chat)
    stars.accept(s)
    return s


# ---------------- pricing
def test_default_prices_and_launch_strike():
    st = fresh()
    assert stars.price_for(st, "2weeks") == 540 and stars.price_for(st, "monthly") == 1000
    lab = stars.plan_label(st, "monthly")
    assert "<s>2,160</s> 1,000 Stars / month" in lab and "Launch price" in lab and "Best value" in lab
    assert stars.plan_label(st, "2weeks") == "2 Weeks · 540 Stars / 2 weeks"
    assert stars.plans(st)["2weeks"]["days"] == 14 and stars.plans(st)["monthly"]["days"] == 30
    assert subs.price(st) == "from 540 Stars"


def test_loyalty_discount_in_stars_default_75():
    st = fresh()
    s = subs.rec(st, MEMBER)
    s["streak"] = 4                                   # loyal after 4 paid periods in a row (pay.loyalty default)
    assert stars.loyalty_off(st) == 75
    assert stars.price_for(st, "monthly", s) == 925 and stars.price_for(st, "2weeks", s) == 465
    stars.set_loyalty(st, 100)
    assert stars.price_for(st, "2weeks", s) == 440


def test_set_price_validation():
    st = fresh()
    stars.set_price(st, "2weeks", "600")
    assert stars.price_for(st, "2weeks") == 600
    for bad in ("0", "10001", "12.5", "abc"):
        try:
            stars.set_price(st, "2weeks", bad)
        except ValueError:
            continue
        raise AssertionError(bad)
    try:
        stars.set_price(st, "weekly", 100)
        raise AssertionError("unknown plan accepted")
    except ValueError:
        pass
    stars.set_promo(st, "monthly", None)
    assert stars.price_for(st, "monthly") == 2160 and "<s>" not in stars.plan_label(st, "monthly")


def test_owner_price_promo_loyalty_commands():
    async def run():
        b, st, sc = StarBot(), fresh(), FakeScanner()
        sent = []

        async def reply(text, **k):
            sent.append(text)
        msg = types.SimpleNamespace(reply_text=reply, text="")
        u = types.SimpleNamespace(effective_chat=types.SimpleNamespace(id=OWNER), effective_message=msg,
                                  callback_query=None, effective_user=None)
        c = ctx(b, st, sc)
        c.args = ["monthly", "1200"]
        await bot.price_cmd(u, c)
        assert stars.plans(st)["monthly"]["price"] == 1200
        c.args = ["monthly", "900"]
        await bot.promo_cmd(u, c)
        assert stars.price_for(st, "monthly") == 900
        c.args = ["monthly", "off"]
        await bot.promo_cmd(u, c)
        assert stars.price_for(st, "monthly") == 1200
        c.args = ["50"]
        await bot.loyalty_cmd(u, c)
        assert stars.loyalty_off(st) == 50
        c.args = ["usdt", "2weeks", "7.5"]                # USDT prices still settable for the hidden checkout
        await bot.price_cmd(u, c)
        import pay
        assert pay.plans(st)["2weeks"]["price"] == 7.5
    asyncio.run(run())


# ---------------- terms gate + member views
def test_terms_required_before_plans_and_no_usdt_wording():
    async def run():
        b, st, sc = StarBot(), fresh(), FakeScanner()
        st["pay_addr"] = "0x" + "ab" * 20
        c = ctx(b, st, sc)
        await subs.on_button(upd(Q("s:sub", MEMBER, b), MEMBER), c, st, sc)
        t = b.edits[-1] if b.edits else b.sent[-1]
        assert "Terms" in t and "not financial advice" in t.lower() and "I accept" in t
        await subs.on_button(upd(Q("s:star:monthly", MEMBER, b), MEMBER), c, st, sc)
        assert not b.invoices                                                   # no invoice before acceptance
        await subs.on_button(upd(Q("s:terms_ok", MEMBER, b), MEMBER), c, st, sc)
        t = b.edits[-1] if b.edits else b.sent[-1]
        assert "Telegram Stars" in t and "1,000 Stars" in t
        home = subs.home_view(st, sc, MEMBER)[0] + subs.plans_view(st, MEMBER)[0]
        for bad in ("USDT", "BEP20", "0xabab"):
            assert bad not in home, bad
        await subs.on_button(upd(Q("s:star:monthly", MEMBER, b), MEMBER), c, st, sc)
        inv = b.invoices[-1]
        assert inv["currency"] == "XTR" and inv["provider_token"] == "" and inv["prices"][0].amount == 1000
        assert inv["payload"].startswith("ax1:") and len(inv["payload"]) <= 128 and len(inv["title"]) <= 32
    asyncio.run(run())


def test_usdt_toggle_brings_back_usdt_views():
    st = fresh()
    st["pay_addr"] = "0x" + "ab" * 20
    accepted_member(st)
    assert "Stars" in subs.plans_view(st, MEMBER)[0]
    st.data["usdt_on"] = True
    assert "USDT" in subs.plans_view(st, MEMBER)[0] and "USDT" in subs.price(st)


# ---------------- pre-checkout
class PCQ:
    def __init__(self, uid, payload, currency="XTR", total=1000):
        self.from_user = types.SimpleNamespace(id=uid)
        self.invoice_payload, self.currency, self.total_amount = payload, currency, total
        self.answered = None

    async def answer(self, ok, error_message=None):
        self.answered = (ok, error_message)


def test_precheckout_validates_plan_payload_user_amount_terms():
    async def run():
        st = fresh()
        s = accepted_member(st)
        inv = stars.new_invoice(st, MEMBER, "monthly", s)
        cases = [(PCQ(MEMBER, inv["payload"]), True),
                 (PCQ(FRIEND, inv["payload"]), False),                  # someone else's invoice
                 (PCQ(MEMBER, inv["payload"], total=999), False),       # amount mismatch
                 (PCQ(MEMBER, inv["payload"], currency="USD"), False),
                 (PCQ(MEMBER, "ax1:deadbeef"), False),                  # unknown payload
                 (PCQ(MEMBER, "junk"), False)]
        for q, want in cases:
            t0 = time.time()
            await subs.on_precheckout(types.SimpleNamespace(pre_checkout_query=q), None, st)
            assert time.time() - t0 < 1.0                              # well inside Telegram's 10 s
            assert q.answered[0] is want, (q.invoice_payload, q.total_amount, q.answered)
            if not want:
                assert q.answered[1]
        s.pop("terms_at")
        q = PCQ(MEMBER, inv["payload"])
        await subs.on_precheckout(types.SimpleNamespace(pre_checkout_query=q), None, st)
        assert q.answered[0] is False and "terms" in q.answered[1].lower()
        assert not subs.active(st, MEMBER)                              # pre-checkout never grants days
    asyncio.run(run())


# ---------------- successful_payment
def pay_update(chat, payload, charge, total=1000):
    sp = types.SimpleNamespace(currency="XTR", total_amount=total, invoice_payload=payload,
                               telegram_payment_charge_id=charge, provider_payment_charge_id="")
    msg = types.SimpleNamespace(chat_id=chat, successful_payment=sp)
    return types.SimpleNamespace(effective_message=msg, effective_user=types.SimpleNamespace(
        full_name="Ada Obi", username="ada", id=chat), effective_chat=types.SimpleNamespace(id=chat))


def test_successful_payment_grants_once_and_pays_referral_once():
    async def run():
        b, st, sc = StarBot(), fresh(), FakeScanner()
        refs.refs(st)["by"][str(MEMBER)] = str(FRIEND)                 # MEMBER was referred by FRIEND
        s = accepted_member(st)
        inv = stars.new_invoice(st, MEMBER, "monthly", s)
        c = ctx(b, st, sc)
        t0 = time.time()
        assert await subs.on_successful_payment(pay_update(MEMBER, inv["payload"], "stxCHARGE1"), c, st)
        until = subs.subs(st)[str(MEMBER)]["until"]
        assert 29.9 * 86400 < until - t0 < 30.1 * 86400
        assert stars.find_charge(st, "stxCHARGE1")["amount"] == 1000
        bal = refs.balance(st, FRIEND)
        assert bal == refs.reward()
        # Telegram may deliver the same update twice: nothing changes
        assert not await subs.on_successful_payment(pay_update(MEMBER, inv["payload"], "stxCHARGE1"), c, st)
        assert subs.subs(st)[str(MEMBER)]["until"] == until and refs.balance(st, FRIEND) == bal
        assert stars.revenue(st, 7) == 1000
        assert any("Charge id" in x for x in b.sent)                    # owner told, with the id for /refund
        # a second, different payment extends access; the referral reward is first-payment only
        inv2 = stars.new_invoice(st, MEMBER, "2weeks", s)
        assert await subs.on_successful_payment(pay_update(MEMBER, inv2["payload"], "stxCHARGE2", 540), c, st)
        assert abs(subs.subs(st)[str(MEMBER)]["until"] - until - 14 * 86400) < 5
        assert refs.balance(st, FRIEND) == bal and stars.revenue(st, 7) == 1540
    asyncio.run(run())


# ---------------- refund
def test_refund_calls_api_and_revokes_days_once():
    async def run():
        b, st, sc = StarBot(), fresh(), FakeScanner()
        s = accepted_member(st)
        inv = stars.new_invoice(st, MEMBER, "2weeks", s)
        c = ctx(b, st, sc)
        await subs.on_successful_payment(pay_update(MEMBER, inv["payload"], "stxR", 540), c, st)
        assert subs.active(st, MEMBER)
        e = await subs.refund(b, st, "stxR")
        assert b.refunds == [(MEMBER, "stxR")] and e["refunded_at"]
        assert not subs.active(st, MEMBER, time.time() + 5)            # the 14 days are gone
        assert stars.revenue(st, 7) == 0
        try:
            await subs.refund(b, st, "stxR")
            raise AssertionError("refunded twice")
        except ValueError as ex:
            assert "already" in str(ex)
        assert len(b.refunds) == 1
        try:
            await subs.refund(b, st, "nope")
            raise AssertionError("unknown charge refunded")
        except ValueError:
            pass
    asyncio.run(run())


def test_refund_keeps_days_when_telegram_refuses():
    async def run():
        b, st, sc = StarBot(refund_ok=False), fresh(), FakeScanner()
        s = accepted_member(st)
        inv = stars.new_invoice(st, MEMBER, "monthly", s)
        await subs.on_successful_payment(pay_update(MEMBER, inv["payload"], "stxF"), ctx(b, st, sc), st)
        until = subs.subs(st)[str(MEMBER)]["until"]
        try:
            await subs.refund(b, st, "stxF")
            raise AssertionError("no error")
        except RuntimeError:
            pass
        assert subs.subs(st)[str(MEMBER)]["until"] == until and not stars.find_charge(st, "stxF").get("refunded_at")
    asyncio.run(run())


def test_refund_keeps_earlier_days():
    s = {"until": time.time() + 40 * 86400}
    stars.revoke_days(s, 30)
    assert 9.9 * 86400 < s["until"] - time.time() < 10.1 * 86400


# ---------------- support + terms commands
def test_paysupport_forwards_to_owner_and_terms_command():
    async def run():
        b, st, sc = StarBot(), fresh(), FakeScanner()
        replies = []

        async def reply(text, **k):
            replies.append(text)
        u = types.SimpleNamespace(effective_chat=types.SimpleNamespace(id=MEMBER), effective_user=types.SimpleNamespace(
            full_name="Ada Obi", username="ada", id=MEMBER),
            effective_message=types.SimpleNamespace(text="/paysupport paid Monthly, no access", reply_text=reply))
        c = ctx(b, st, sc)
        await bot.paysupport_cmd(u, c)
        assert any("Payment help" in x and "no access" in x for x in b.sent)
        u.effective_message.text = "/terms"
        await bot.terms_cmd(u, c)
        assert "not financial advice" in replies[-1].lower() and "/paysupport" in replies[-1]
        assert "risk" in replies[-1].lower() and "digital access" in replies[-1].lower()
    asyncio.run(run())

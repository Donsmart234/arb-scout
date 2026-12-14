import asyncio
import time
import types

import bot
import subs
from state import State
from test_bot_flow import FakeBot, FakeScanner, Msg


class Q:
    def __init__(self, data, chat_id, b):
        self.data, self.message = data, types.SimpleNamespace(chat_id=chat_id, message_id=5)
        self.answers, self.edited = [], []

    async def answer(self, *a, **k):
        self.answers.append(a)

    async def edit_message_text(self, text, **k):
        self.edited.append(text)


def upd(q, chat_id):
    user = types.SimpleNamespace(full_name="Ada Obi", username="ada", id=chat_id)
    return types.SimpleNamespace(callback_query=q, effective_chat=types.SimpleNamespace(id=chat_id, type="private"),
                                 effective_user=user, effective_message=None)


def ctx(b, st, sc):
    return types.SimpleNamespace(bot=b, application=types.SimpleNamespace(bot_data={"state": st, "scanner": sc}),
                                 args=[])


def test_subscribe_approve_then_alerts_only_sports():
    async def run():
        b, st, sc = FakeBot(), State(), FakeScanner()
        st.owner = 42
        st["pay_addr"] = "0x" + "ab" * 20
        st.data["usdt_on"] = True   # USDT checkout is behind the owner toggle (default off)
        c = ctx(b, st, sc)
        await subs.on_button(upd(Q("s:sub", 7, b), 7), c, st, sc)
        assert "0xabab" not in b.edits[-1] and "BEP20" in b.edits[-1] and "₦" not in b.edits[-1]
        await subs.on_button(upd(Q("s:plan:2weeks", 7, b), 7), c, st, sc)
        assert "0x" + "ab" * 20 in b.edits[-1] and "6.99" in b.edits[-1] and "other network" in b.edits[-1]
        await subs.on_button(upd(Q("s:det:1", 7, b), 7), c, st, sc)   # not active yet -> pitch
        assert "Subscribe" in b.edits[-1] or "Access" in b.edits[-1]
        await subs.handle_hash(b, st, 7, "0x" + "1" * 64, rpc=types.SimpleNamespace(enabled=False))
        assert any("Payment to check" in t and "bscscan.com/tx/" in t for t in b.sent)
        q = Q("s:ok:7", 7, b)
        await subs.on_button(upd(q, 7), c, st, sc)                    # non-owner can't approve
        assert not subs.active(st, 7)
        q = Q("s:ok:7", 42, b)
        await subs.on_button(upd(q, 42), c, st, sc)
        assert subs.active(st, 7) and "Approved" in q.edited[-1]
        n0 = len(b.sent)
        s = await bot.run_and_alert(b, st, sc)
        assert len(b.sent) == n0 + 1 and "to review" in b.sent[-1]       # scan results go to the owner only
        assert subs.visible(st, sc) == []                                 # nothing reaches members unpublished
        subs.rec(st, 8)                                                   # a non-payer
        hv = subs.home_view(st, sc, 8)[0]
        assert "No plays live" in hv                                      # peek counts published plays only
        n1 = len(b.sent)
        q = Q("pub:1", 42, b)
        await bot.on_button(types.SimpleNamespace(callback_query=q, effective_chat=types.SimpleNamespace(id=42),
                                                  effective_message=None), c)
        pushed = b.sent[n1:]
        assert any("New play" in x for x in pushed)                       # active member gets the play
        assert any("Locked" in x and "Bet" not in x for x in pushed)      # non-member gets one locked teaser
        hv = subs.home_view(st, sc, 8)[0]
        assert "Members only" in hv and "live now" in hv and "Example, expired" in hv and "How it works" in hv
        for leak in ("arbitrage", "sure-bet", "Sure-bet", "boost"):
            assert leak not in hv
        n2 = len(b.sent)
        q = Q("pub:2", 42, b)
        await bot.on_button(types.SimpleNamespace(callback_query=q, effective_chat=types.SimpleNamespace(id=42),
                                                  effective_message=None), c)
        assert sum("Locked" in x for x in b.sent[n2:]) == 0               # teaser at most once a day
        await subs.on_button(upd(Q("s:det:1", 7, b), 7), c, st, sc)
        assert "%" in b.edits[-1] and "Recalculate" not in b.edits[-1]
        return st
    st = asyncio.run(run())
    assert "Ada Obi" in subs.subs_text(st)


def test_grant_extends_from_current_expiry():
    async def run():
        st = State()
        st.owner = 1
        now = time.time()
        u1 = await subs.grant(st, 9, 7, now=now)
        u2 = await subs.grant(st, 9, 7, now=now)
        return u1, u2, now
    u1, u2, now = asyncio.run(run())
    assert round((u2 - now) / 86400) == 14

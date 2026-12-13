import asyncio
import types

import pytest

import bot
import config
import fx
import refs
import subs
from state import State
from test_bot_flow import FakeBot, FakeScanner
from test_subs import Q, ctx, upd


class Reply:
    def __init__(self, b, chat_id):
        self.b, self.chat_id, self.text = b, chat_id, ""

    async def reply_text(self, text, **kw):
        self.b.sent.append(text)


def start_upd(b, chat_id, text=""):
    u = types.SimpleNamespace(full_name=f"User {chat_id}", username=f"u{chat_id}", id=chat_id)
    m = Reply(b, chat_id)
    m.text = text
    return types.SimpleNamespace(callback_query=None, effective_chat=types.SimpleNamespace(id=chat_id, type="private"),
                                 effective_user=u, effective_message=m)


def setup():
    b, st, sc = FakeBot(), State(), FakeScanner()
    b.username = "ArbixTestBot"
    st.owner = 42
    st["payinfo"] = "Opay 0123456789 Ada"
    return b, st, sc


async def start_with(b, st, sc, chat_id, payload=None):
    c = ctx(b, st, sc)
    c.args = [payload] if payload else []
    await subs.on_start(start_upd(b, chat_id), c, st, sc)


async def approve(b, st, sc, chat_id):
    c = ctx(b, st, sc)
    await subs.on_button(upd(Q(f"s:ok:{chat_id}", 42, b), 42), c, st, sc)


def test_link_uses_runtime_username_and_no_hardcoded_handle():
    assert refs.link("@ArbixBot", "K7Q4MZ2X") == "https://t.me/ArbixBot?start=ref_K7Q4MZ2X"
    assert refs.link("", "K7Q4MZ2X") == ""
    st = State()
    text, kb = subs.ref_view(st, 7, "SomeBot")
    assert f"https://t.me/SomeBot?start=ref_{refs.code_for(st, 7)}" in text and "ref_7" not in text
    assert f"Earn ₦{config.REF_REWARD_NGN:,.0f} for every friend who subscribes." in text
    assert "guarantee" not in text.lower()


def test_no_self_or_owner_referral_and_new_users_only():
    async def run():
        b, st, sc = setup()
        await start_with(b, st, sc, 5)
        await start_with(b, st, sc, 5, "ref_5")            # self
        await start_with(b, st, sc, 6, "ref_6")            # self, new user
        await start_with(b, st, sc, 7, "ref_42")           # owner as referrer
        await start_with(b, st, sc, 8)                     # seen first without a link...
        await start_with(b, st, sc, 8, "ref_5")            # ...so a later link doesn't count
        await start_with(b, st, sc, 9, "ref_5")            # genuine new user
        await start_with(b, st, sc, 9, "ref_6")            # can't be changed later
        return st
    st = asyncio.run(run())
    assert refs.refs(st)["by"] == {"9": "5"}


def test_reward_only_on_first_approved_payment_and_once_per_user():
    async def run():
        b, st, sc = setup()
        await start_with(b, st, sc, 5)
        await start_with(b, st, sc, 9, "ref_5")
        await bot.grant_cmd(types.SimpleNamespace(effective_chat=types.SimpleNamespace(id=42, type="private"),
                                                  effective_message=Reply(b, 42), callback_query=None),
                            types.SimpleNamespace(bot=b, args=["9", "7"],
                                                  application=types.SimpleNamespace(bot_data={"state": st, "scanner": sc})))
        assert refs.balance(st, 5) == 0                    # /grant is not a payment
        await approve(b, st, sc, 9)
        n_after_first = refs.balance(st, 5)
        assert any("referral reward" in t for t in b.sent)
        await approve(b, st, sc, 9)                        # renewal: no second reward
        subs.subs(st)["9"]["approvals"] = 0                # even if the counter were reset
        await approve(b, st, sc, 9)
        return st, n_after_first
    st, first = asyncio.run(run())
    assert first == config.REF_REWARD_NGN
    assert refs.balance(st, 5) == config.REF_REWARD_NGN
    assert refs.refs(st)["users"]["5"]["count"] == 1


def test_first_payment_only_when_referred_user_paid_before():
    st = State()
    st.owner = 42
    refs.refs(st)["by"]["9"] = "5"
    assert refs.on_payment_approved(st, 9, first_payment=False) is None
    assert refs.balance(st, 5) == 0


def test_payout_lowers_balance_and_rejects_overpay():
    st = State()
    st.owner = 42
    refs.acct(st, 5)["earned"] = 1500
    with pytest.raises(ValueError):
        refs.payout(st, 5, 2000)
    paid, bal = refs.payout(st, 5, 500)
    assert (paid, bal) == (500, 1000) and refs.balance(st, 5) == 1000
    paid, bal = refs.payout(st, 5)                         # default: the full balance
    assert (paid, bal) == (1000, 0)
    with pytest.raises(ValueError):
        refs.payout(st, 5)
    assert refs.refs(st)["users"]["5"]["paid"] == 1500


def test_payout_command_owner_only_and_notifies():
    async def run():
        b, st, sc = setup()
        refs.acct(st, 5)["earned"] = 1000
        c = types.SimpleNamespace(bot=b, args=["5", "400"],
                                  application=types.SimpleNamespace(bot_data={"state": st, "scanner": sc}))
        stranger = types.SimpleNamespace(effective_chat=types.SimpleNamespace(id=5, type="private"),
                                         effective_message=Reply(b, 5), callback_query=None)
        await bot.payout_cmd(stranger, c)
        assert refs.balance(st, 5) == 1000
        owner = types.SimpleNamespace(effective_chat=types.SimpleNamespace(id=42, type="private"),
                                      effective_message=Reply(b, 42), callback_query=None)
        await bot.payout_cmd(owner, c)
        return b, st
    b, st = asyncio.run(run())
    assert refs.balance(st, 5) == 600
    assert any("Referral payout sent" in t for t in b.sent)
    assert "Referral balances owed" in subs.subs_text(st) and "₦600" in subs.subs_text(st)


def withdraw_flow(b, st, sc, chat_id, method, details_text, network=None):
    async def run():
        c = ctx(b, st, sc)
        await subs.on_button(upd(Q("s:wd", chat_id, b), chat_id), c, st, sc)
        await subs.on_button(upd(Q(f"s:wdm:{method}", chat_id, b), chat_id), c, st, sc)
        if network:
            await subs.on_button(upd(Q(f"s:wdn:{network}", chat_id, b), chat_id), c, st, sc)
        m = start_upd(b, chat_id, details_text)
        assert await subs.on_text(m, c, st, sc)
        await subs.on_button(upd(Q("s:wdc", chat_id, b), chat_id), c, st, sc)
    asyncio.run(run())


def test_withdraw_naira_request_mark_paid():
    b, st, sc = setup()
    subs.rec(st, 5)["until"] = __import__("time").time() + 86400      # withdrawals need an active membership
    refs.acct(st, 5)["earned"] = 1500
    withdraw_flow(b, st, sc, 5, "ngn", "Opay, 0123456789, Ada Obi")
    req = refs.pending(st, 5)
    assert req and req["ngn"] == 1500 and req["account"] == "0123456789" and req["method"] == "ngn"
    card = next(t for t in b.sent if "Referral withdrawal request" in t)
    assert "₦1,500" in card and "$" in card and "Opay" in card
    assert refs.can_withdraw(st, 5)                        # one pending request at a time
    asyncio.run(subs.on_button(upd(Q("s:wp:5", 5, b), 5), ctx(b, st, sc), st, sc))   # not the owner
    assert refs.pending(st, 5)
    asyncio.run(subs.on_button(upd(Q("s:wp:5", 42, b), 42), ctx(b, st, sc), st, sc))
    assert refs.pending(st, 5) is None and refs.balance(st, 5) == 0
    assert any("Withdrawal paid" in t for t in b.sent)


def test_withdraw_usdt_amount_reject_keeps_balance(monkeypatch):
    monkeypatch.setitem(fx._cache, "rate", 1500.0)
    b, st, sc = setup()
    subs.rec(st, 6)["until"] = __import__("time").time() + 86400
    refs.acct(st, 6)["earned"] = 3000
    withdraw_flow(b, st, sc, 6, "usd", "TXYZabcdefghijkmnopqrstuvwxyz12345", network="TRC20")
    req = refs.pending(st, 6)
    assert req and req["usd"] == 2.0 and req["network"] == "TRC20"
    asyncio.run(subs.on_button(upd(Q("s:wr:6", 42, b), 42), ctx(b, st, sc), st, sc))
    assert refs.pending(st, 6) is None and refs.balance(st, 6) == 3000


def test_withdraw_minimum_and_rate_fallback(monkeypatch):
    monkeypatch.setitem(fx._cache, "rate", None)
    monkeypatch.setattr(config, "USD_NGN_RATE", 1500.0)
    assert refs.to_usd(3000) == 2.0
    st = State()
    refs.acct(st, 5)["earned"] = 500
    assert "minimum" in refs.can_withdraw(st, 5)
    with pytest.raises(ValueError):
        refs.make_request(st, 5, "ngn", {"bank": "x", "account": "0123456789", "name": "y"})
    assert refs.valid_bank("Opay, 12345, Ada") is None
    assert refs.valid_address("BEP20", "0x" + "a" * 40) and not refs.valid_address("BEP20", "0x123")


def test_refs_persist_in_state(tmp_path):
    p = tmp_path / "s.json"
    st = State(str(p))
    refs.acct(st, 5)["earned"] = 500
    refs.refs(st)["by"]["9"] = "5"
    st.save_file()
    st2 = State(str(p))
    st2.load_file()
    assert refs.balance(st2, 5) == 500 and refs.refs(st2)["by"] == {"9": "5"}


def test_saved_crypto_flags_forced_off():
    st = State()
    st.load_dict({"crypto": True, "nft": True, "bank": 5000})
    assert st["crypto"] is False and st["nft"] is False and st["bank"] == 5000

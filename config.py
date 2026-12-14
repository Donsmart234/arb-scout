"""All settings come from the environment. Secrets are never logged."""
import os


def _f(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return float(default)


TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
SCAN_TOKEN = os.environ.get("SCAN_TOKEN", "").strip()
OWNER_CHAT_ID = os.environ.get("OWNER_CHAT_ID", "").strip()
PUBLIC_URL = (os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL") or "").strip().rstrip("/")
PORT = int(os.environ.get("PORT", "0") or 0)
TZ = os.environ.get("TZ_NAME", "Africa/Lagos")

BANK_NGN = _f("BANK_NGN", 70000)
MIN_MARGIN = _f("MIN_MARGIN", 1)                 # % worst-case return for sports arbs (owner lowered 2 -> 1, 2026-12-14)
CBANK_USD = _f("CBANK_USD", 50)
MIN_CRYPTO_MARGIN = _f("MIN_CRYPTO_MARGIN", 1)   # % net
MIN_P2P_MARGIN = _f("MIN_P2P_MARGIN", 1.5)       # % net
MIN_NFT_MARGIN = _f("MIN_NFT_MARGIN", 3)         # % net
CEX_TAKER_FEE = _f("CEX_TAKER_FEE", 0.1)         # % per exchange (override per exchange: FEE_OKX=0.08 ...)
P2P_FEE = _f("P2P_FEE", 0.0)                     # % per side (Bybit/Binance P2P takers pay 0 today)
NFT_MARKET_FEE = _f("NFT_MARKET_FEE", 2.0)       # % Magic Eden taker fee per side (estimate)
STAKE_BOOST_FACTOR = _f("STAKE_BOOST_FACTOR", 1.2)  # default (conservative) boosted = 1.2 x normal
# Observed 2026-12-12: UFC 335 boosts were 1.5x; Man City v Chelsea (football) boosts were 1.2x (1.57->1.88, 4.80->5.76).
STAKE_BOOST_FACTORS = {"mma": _f("STAKE_BOOST_MMA", 1.5), "football": _f("STAKE_BOOST_FOOTBALL", 1.2)}
STAKE_BOOST_MAX_USD = _f("STAKE_BOOST_MAX_USD", 20)   # default: the lower cap seen, so we never over-stake
# per-sport caps seen on Stake slips (2026-12-12): football boosts $20, UFC boosts $30
STAKE_BOOST_MAX_BY_SPORT = {"football": _f("STAKE_BOOST_MAX_FOOTBALL", 20), "mma": _f("STAKE_BOOST_MAX_MMA", 30)}
# Sportsbooks only: crypto (CEX gaps, naira P2P) and NFT scans are switched off. The modules stay in the repo,
# unused; set CRYPTO_ON=1 / NFT_ON=1 only to bring them back deliberately.
CRYPTO_ON = os.environ.get("CRYPTO_ON", "0").strip().lower() in ("1", "true", "on")
NFT_ON = os.environ.get("NFT_ON", "0").strip().lower() in ("1", "true", "on")

BRAND = (os.environ.get("BRAND", "") or "Arbix").strip()

# Referrals: a reward per friend whose first payment the owner approves. The bot only records balances and
# withdrawal requests; the owner pays out manually.
REF_REWARD_NGN = _f("REF_REWARD_NGN", 500)
REF_MIN_WITHDRAW_NGN = _f("REF_MIN_WITHDRAW_NGN", 1000)
USD_NGN_RATE = _f("USD_NGN_RATE", 1500)

MIN_START_MIN = 10
MAX_EDGE_PCT = _f("MAX_EDGE_PCT", 15)   # pure arb above this is almost always a bad join or a stale/void price
MAX_BOOST_EDGE_PCT = _f("MAX_BOOST_EDGE_PCT", 30)   # Stake boost plays run ~20% by design (UFC 335: 19-21%)
MAX_START_H = 72
SPORT_REQUEST_BUDGET = 200
CONCURRENCY = 4
TIMEOUT_S = 15
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")


def fee_for(exchange: str) -> float:
    return _f("FEE_" + exchange.upper(), CEX_TAKER_FEE)

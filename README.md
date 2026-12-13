# Arbix (formerly Arb Scout)

Telegram bot that scans sportsbooks for arbitrage and sends read-only alerts to its owner, who reviews each deal
and publishes the ones members should see. Crypto/NFT scanning is switched off (sportsbooks only; the old
modules remain in `markets/`, unused). Brand name comes from the `BRAND` env (default Arbix). Referral rewards:
`REF_REWARD_NGN` (500), `REF_MIN_WITHDRAW_NGN` (1000), `USD_NGN_RATE` fallback (1500). Optional
`SET_BOT_PROFILE=1` sets the public bot description at startup. It never places bets, trades, signs anything or holds keys.

## Commands

| Command | What it does |
|---|---|
| `/start` | Welcome card (bank, margin, last scan) with buttons: 🔍 Scan now, 📊 Deals, 💰 Set bank, 📚 Sources. The first person to `/start` in a private chat becomes the owner (or set `OWNER_CHAT_ID`). |
| `/scan` | Scan now. One "loading" message updates live (▰▱ progress bar, source being checked, ✅/⚠️/⛔ per source, elapsed time), then becomes the summary; new or improved deals follow as separate messages. |
| `/deals` | Re-send the open opportunities from the last scan (best 10). |
| `/stake 50000 [deal#]` | Split an amount across the legs of the best (or the chosen) sports deal, with payouts and worst-case profit after rounding. |
| `/bank 70000` | Default naira bankroll used in alerts and the **Split** button. |
| `/min 3` | Minimum sports margin (%) that triggers an alert (default 2). |
| `/cbank 50` | Crypto bankroll in USD for CEX-gap sizing (default $50). |
| `/crypto on\|off` | CEX spot gaps (Binance, Bybit, OKX, KuCoin, Gate, MEXC) + naira P2P spread (Bybit, Binance). |
| `/nft on\|off` | NFT floor vs bid (Magic Eden only; OpenSea/Blur need API keys and are shown as unavailable). |
| `/books` | Status board: ✅ working / ⚠️ no data or unavailable / ⛔ blocked, with counts and why. |
| `/help` | Command list. |

Alerts use HTML: headline with margin, worst-case profit right under it, then one `Place on <book>: amount @ odds` line per leg (monospace, aligned), totals, and a short italic risk line. Times are WAT.

Each deal has two buttons: **Split ₦X** (stake split for your bankroll) and **Refresh odds** (re-fetches only that
event's books with a live progress message, recomputes, or says the arb is gone).

Scheduled scans run every 6 hours (00/06/12/18 UTC) via GitHub Actions; they send results only (no loading message).
A deal is re-alerted only if its margin improves by at least 1 point.

## How deals are found

* **Pure arbs**: same event (Betradar `sr:match` id, or fuzzy names + start time ±30 min) and same market across books,
  best price per outcome, `sum(1/odds) < 1`. Markets: football 1X2, Over/Under 2.5, BTTS; MMA/boxing/tennis/basketball
  2-way winner. 2-way and 3-way markets are never mixed; a 2-way fight market is flagged when another book prices a draw.
* **Stake boost arbs**: Stake marks enhanced prices (`incentives { type: ENHANCED_PRICE, market }`) but its public API
  does not say which outcome is boosted or the boosted price. Every boost seen on 2026-12-12 was exactly 1.5× the normal
  price, so the boosted price is estimated as `floor(normal × 1.5, 2dp)` (env `STAKE_BOOST_FACTOR`). If Stake shows
  fewer boosts than outcomes the alert is labelled "Possible boost arb". Always confirm the price on the Stake slip.
  Boost legs are capped at $30 (env `STAKE_BOOST_MAX_USD`); the other legs are scaled down to match.
* Events starting in under 10 minutes or more than 72 hours away are ignored.
* Stakes are rounded to ₦10 / $0.01, payouts recomputed, and the worst case is shown. USD legs use the live
  USD/NGN rate from open.er-api.com (cached 6 h).

Every alert ends with the risk line: odds move; place the boosted/rarer leg first and confirm the accepted stake;
books may limit accounts that arb; not financial advice.

## Sources

| Source | Status from a US sandbox (2026-12-12) |
|---|---|
| SportyBet NG (public JSON) | works (burst rate limit: the adapter waits 1.5 s between calls, retries once) |
| Stake.com (public GraphQL) | works |
| MSport NG (public JSON, header `operId: 2`) | works (next ~50 events per sport) |
| Betway NG (public sportsapi) | works (football 1X2 + BTTS, tennis winner) |
| 1xBet (LineFeed) | blocked (redirect to /en/block); retried each scan, may work from Frankfurt |
| Bet9ja (feapi) | blocked (Akamai 403); probe only, parser pending a real sample |
| Binance/OKX/KuCoin/Gate/MEXC tickers | work (Binance via data-api.binance.vision fallback) |
| Bybit spot | blocked from US; may work from Frankfurt |
| Bybit P2P USDT/NGN | works |
| Binance P2P USDT/NGN | reachable, returns no NGN ads (Binance paused naira P2P) |
| Magic Eden | works (same-marketplace floor vs pool bid) |
| OpenSea / Blur | unavailable without API keys |

No captcha/Cloudflare bypass, headless browsers or proxies: a source that challenges is reported as blocked.
One scan stays well under 200 sports requests (≈30 typical), concurrency 4, 15 s timeouts.

## Bot profile

`assets/avatar.png` (640×640) is the bot's profile photo, set once with Bot API `setMyProfilePhoto`
(`InputProfilePhotoStatic`, `attach://`). Description, short description and the command menu were set with
`setMyDescription` / `setMyShortDescription` / `setMyCommands` (default language only; the `ia` description is
reserved for owner storage). The bot also re-registers its command list on start-up.

## Persistence (zero cost)

Render's disk is ephemeral. Settings (bank, min margin, toggles) and the alert dedupe list live in the Supabase
row `arb:state` of table `fra_records` when `SUPABASE_URL` + `SUPABASE_KEY` (or `SUPABASE_SERVICE_KEY`) are set.
Without them they live in one unpinned bot message in the owner chat (its id kept in the bot description for language
code `ie`). An old pinned state message is migrated on first start, unpinned, and deleted once Supabase holds it. The owner id comes from `OWNER_CHAT_ID`, or, if unset, is
stored in the bot's description for language code `ia` so it survives restarts. Setting `OWNER_CHAT_ID` is recommended.

## Deploy (Render free, Frankfurt)

1. Push this repo to GitHub, create the service from `render.yaml` (Blueprint).
2. Env on Render: `TELEGRAM_BOT_TOKEN`, `SCAN_TOKEN` (any long random string), `OWNER_CHAT_ID` (optional but
   recommended; the bot tells you your id on `/start`). `RENDER_EXTERNAL_URL` is set by Render and switches on webhook mode.
3. GitHub repo secrets for the cron workflow: `ARB_SCOUT_URL` (e.g. `https://arb-scout.onrender.com`) and `SCAN_TOKEN`.
4. Open the bot, `/start`, then `/scan`.

Optional env: `SUPABASE_URL`, `SUPABASE_KEY`, `GH_DISPATCH_TOKEN`, `BANK_NGN`, `MIN_MARGIN`, `CBANK_USD`, `MIN_CRYPTO_MARGIN` (1), `MIN_P2P_MARGIN` (1.5),
`MIN_NFT_MARGIN` (3), `CEX_TAKER_FEE` (0.1) or per exchange `FEE_OKX=0.08` etc., `P2P_FEE` (0), `NFT_MARKET_FEE` (2),
`NFT_COLLECTIONS` (comma list of Magic Eden symbols), `CRYPTO_ON`/`NFT_ON` (1/0), `FX_FALLBACK_NGN` (1500).

## Relay for sources that block Render (Stake, SportyBet, Binance, Bybit P2P)

From Render Frankfurt, Stake answers 403 (its geo "ip-blocked" page), SportyBet's CloudFront WAF answers 202
with an empty body, Binance bans the shared IP for request weight (418) and Bybit P2P is denied by Akamai.
`GET /diag?token=SCAN_TOKEN` (or header `X-Scan-Token`) probes every source from the server and shows why.

`scripts/remote_fetch.py` runs on the GitHub Actions runner, records those sources' public JSON with the same client
the bot uses and POSTs it (gzip) to `/ingest`. When the server's own request is blocked, the scan replays the relay
data (valid 6.5 h) through the normal parsers and the summary says e.g. `Stake · via relay, 12 min old`.
No proxies and no challenge solving. Optional `GH_DISPATCH_TOKEN` (token allowed to run Actions on the repo; also
`GH_REPO`, `GH_WORKFLOW`) lets a Telegram `/scan` ask GitHub for a fresh relay run when the data is >30 min old.

## Development

```
python -m venv .venv && .venv/bin/pip install -r requirements.txt pytest
.venv/bin/python -m pytest -q          # unit + recorded-fixture tests
.venv/bin/python scripts/smoke.py      # one live scan, prints sources and deals (sends nothing)
```
Run locally against Telegram (long polling) by setting `TELEGRAM_BOT_TOKEN` without `PUBLIC_URL`.

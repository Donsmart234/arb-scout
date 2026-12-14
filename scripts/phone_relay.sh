#!/data/data/com.termux/files/usr/bin/bash
# Arbix phone relay (Termux on Android).
# Your phone is on a Nigerian connection, which Stake, SportyBet, Bet9ja and BetKing accept. Every 10 minutes this
# reads Stake (incl. its price boosts), SportyBet, Bet9ja, 1xBet, BetKing and Nairabet public odds and sends them to your Arbix server, so every scan uses fresh prices.
# Read-only: no bets, no logins, no wallets. Stop it any time with Ctrl+C or by closing Termux.
#
# Install (the full command with your token is in the Arbix app, Sources, Phone relay):
#   curl -fsSL https://arb-scout.onrender.com/relay.sh | ARB_URL=... ARB_TOKEN=... bash
# Start again later:  arb-relay
set -e
DIR="$HOME/arb-scout"
CONF="$HOME/.arbscout"

say() { printf '\033[1;34m[arb]\033[0m %s\n' "$*"; }

if [ -n "$ARB_TOKEN" ]; then
  umask 077
  printf 'ARB_URL=%s\nARB_TOKEN=%s\n' "${ARB_URL:-https://arb-scout.onrender.com}" "$ARB_TOKEN" > "$CONF"
fi
[ -f "$CONF" ] || { echo "Missing token. Copy the setup command from the Arbix app (Sources, Phone relay)."; exit 1; }
. "$CONF"

if ! command -v python >/dev/null 2>&1 || ! command -v git >/dev/null 2>&1; then
  say "Installing Python and git (one time, a few minutes)"
  pkg update -y >/dev/null 2>&1 || true
  pkg install -y python git termux-api >/dev/null 2>&1 || pkg install -y python git
fi

if [ -d "$DIR/.git" ]; then
  git -C "$DIR" pull -q --ff-only || true
else
  say "Downloading Arbix relay"
  git clone -q --depth 1 https://github.com/Donsmart234/arb-scout.git "$DIR"
fi

if ! python -c "import aiohttp, tzdata" >/dev/null 2>&1; then
  say "Installing aiohttp (one time)"
  export AIOHTTP_NO_EXTENSIONS=1 MULTIDICT_NO_EXTENSIONS=1 YARL_NO_EXTENSIONS=1 FROZENLIST_NO_EXTENSIONS=1 PROPCACHE_NO_EXTENSIONS=1
  pip install -q "aiohttp>=3.9,<4" tzdata
fi

# shortcut so you can type `arb-relay` next time
mkdir -p "$PREFIX/bin"
printf '#!/data/data/com.termux/files/usr/bin/bash\nexec bash %s/scripts/phone_relay.sh\n' "$DIR" > "$PREFIX/bin/arb-relay"
chmod +x "$PREFIX/bin/arb-relay"
# one-tap home-screen button (needs the Termux:Widget app)
mkdir -p "$HOME/.shortcuts"
printf '#!/data/data/com.termux/files/usr/bin/bash\nexec bash %s/scripts/phone_relay.sh\n' "$DIR" > "$HOME/.shortcuts/Arb Relay"
chmod +x "$HOME/.shortcuts/Arb Relay"
# start by itself after a reboot (needs the Termux:Boot app, opened once)
mkdir -p "$HOME/.termux/boot"
printf '#!/data/data/com.termux/files/usr/bin/bash\ntermux-wake-lock 2>/dev/null\nexec bash %s/scripts/phone_relay.sh\n' "$DIR" > "$HOME/.termux/boot/arb-relay"
chmod +x "$HOME/.termux/boot/arb-relay"

command -v termux-wake-lock >/dev/null 2>&1 && termux-wake-lock || true
say "Relay running. Keep Termux open in the background. Ctrl+C to stop."
cd "$DIR"
while true; do
  git pull -q --ff-only >/dev/null 2>&1 || true
  echo "---- $(date '+%H:%M:%S')"
  ARB_SCOUT_URL="$ARB_URL" SCAN_TOKEN="$ARB_TOKEN" python scripts/remote_fetch.py --only Stake,SportyBet,Bet9ja,1xBet,BetKing,Nairabet || true
  sleep 600
done

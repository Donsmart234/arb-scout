"""22Bet and Melbet: same LineFeed platform and JSON as 1xBet (books/onexbet.parse), served on their own domains at
/service-api/LineFeed/Get1x2_VZip (the bare /LineFeed path redirects). Public, no login. The feed returns the top
50 pre-match events per sport. No Betradar ids: events join other books by team names + start time.
Their .ng mirrors sit behind a Cloudflare challenge from datacenter IPs; the .com hosts answer plain JSON."""
from __future__ import annotations

from books import onexbet
from books.base import Book
from net import Blocked

PATH = "/service-api/LineFeed/Get1x2_VZip"
QUERY = "?sports={sid}&count=50&lng=en&mode=4&country=132&getEmpty=true"


class OneXFamily(Book):
    hosts: tuple = ()

    async def fetch(self, http, sports=None):
        errs = []
        for host in self.hosts:
            recs = []
            try:
                for sport in sports or self.sports:
                    data = await http.get(host + PATH + QUERY.format(sid=onexbet.SPORT_IDS[sport]))
                    if isinstance(data, dict) and data.get("Success") is False:
                        raise RuntimeError(str(data.get("Error") or "feed error")[:80])
                    recs += onexbet.parse(sport, data, host, book=self.name)
                return recs
            except Blocked as e:
                errs.append(f"{host[8:]}: {str(e)[:60]}")
            except Exception as e:  # noqa: BLE001
                errs.append(f"{host[8:]}: {type(e).__name__} {str(e)[:50]}")
        raise Blocked(" | ".join(errs)[:300])


class TwentyTwoBet(OneXFamily):
    name = "22Bet"
    hosts = ("https://22bet.com", "https://22bet.ng")


class Melbet(OneXFamily):
    name = "Melbet"
    hosts = ("https://melbet.com", "https://melbet.ng")

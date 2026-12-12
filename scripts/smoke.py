"""Live smoke scan from wherever this runs. Prints book status and every opportunity >= --min (default 0).
No Telegram needed; nothing is sent. Usage: python scripts/smoke.py [--min 0] [--save-fixtures]"""
from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import fmt  # noqa: E402
from progress import Progress  # noqa: E402
from scanner import Scanner  # noqa: E402
from state import State  # noqa: E402


def plain(html: str) -> str:
    return re.sub(r"<[^>]+>", "", html).replace("&amp;", "&").replace("&quot;", '"')


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min", type=float, default=0.0)
    ap.add_argument("--show", type=int, default=12)
    a = ap.parse_args()
    st = State()
    sc = Scanner()
    prog = Progress("Scan", sc.source_names(st))
    summary = await sc.scan(st, min_margin=a.min, progress=prog)
    print(plain(prog.text()))
    print("SUMMARY", summary)
    rate, live = sc.fx
    print(f"FX USD/NGN {rate} ({'live' if live else 'fallback'})")
    print("\nBOOKS")
    for b in sc.books:
        print(f"  {b.name:10s} {b.status}")
    for k, v in sc.other_status.items():
        print(f"  {k:10s} {v['status']}")
    kinds = {}
    for d in sc.deals:
        kinds[d.kind] = kinds.get(d.kind, 0) + 1
    print("\nDEALS by kind", kinds, f"(>= {a.min}% shown; alert threshold is {st['min']}% for sports)")
    for d in sc.deals[:a.show]:
        print("\n" + "-" * 60)
        print(plain(fmt.deal_text(d, float(st["bank"]), rate, live)))


if __name__ == "__main__":
    asyncio.run(main())

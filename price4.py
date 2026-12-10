#!/usr/bin/env python3
"""price4.py C → print P_depop, Pp_posh, P_grailed, P_ebay, P_whatnot (or SKIP if over cap).

Depop / Poshmark formulas match mk2.py.
Grailed prices are whole USD; eBay.ca and Whatnot (Canada) prices are CAD .99.
Sources and assumptions: /workspace/box_research/BRIEF_GRAILED_EBAY.md and
/workspace/box_research/BRIEF_WHATNOT.md

Usage:
  python3 /workspace/box_research/price4.py 20
  python3 /workspace/box_research/price4.py 10 20 30
  python3 /workspace/box_research/price4.py 20 --ebay-store premium
"""
from __future__ import annotations

import argparse
import math
import sys

# Bank of Canada daily average, 2026-12-07: 1 USD = 1.4239 CAD
# https://www.bankofcanada.ca/rates/exchange/daily-exchange-rates/
USD_CAD = 1.4239

DEPO_MAX = 145.99  # raised 4:06 PM Dec 10 (Graham, $22.50 listing floor, C<=100); was 139.99
POSH_MAX = 154     # raised 4:06 PM Dec 10 (Graham, $22.50 listing floor, C<=100); was 145
C_CAP = 100.00  # hard supplier-cost cap (was 70, before that 60): C = qty-1 price of the exact colour+size + shipping to Canada. Raised to 100 at 4:00 PM Dec 10 (Graham).
FLOOR = 22.50  # Dec 10 4:06 PM (Graham): listing profit floor 15 -> 22.50 for Depop/Poshmark, so offers have wiggle room (offers themselves keep a $15 minimum). Grailed/eBay/Whatnot unchanged at 15.
GRAILED_MAX = 64  # USD; ~C$91 at USD_CAD. Under Grailed's $120 reduced-fee break.
EBAY_MAX = 64.99
WHATNOT_MAX = 64.99  # CAD; Canadian sellers list in CAD (CAD FAQ)

# Whatnot Canada, Standard tier (C$0-C$9,999 sales per 4 weeks), Fashion: 8% commission
# on the item sale price only (shipping and buyer taxes excluded).
# https://help.whatnot.com/hc/en-us/articles/4847069165965-Whatnot-seller-fees
WHATNOT_COMM_RATE = 0.08
# Payment processing, US/Canada/Australia: 2.9% of total order value (item + buyer-paid
# shipping + taxes) + $0.30 per transaction. Base formula assumes buyer-paid shipping
# and taxes add nothing; use --whatnot-ship / --whatnot-tax-rate for a buffer.
WHATNOT_PP_RATE = 0.029
WHATNOT_PP_FIXED = 0.30

# Grailed, sales on/after 2026-05-20, under $120: 6% commission, min $1.99 USD
# https://support.grailed.com/hc/en-us/articles/30282580172045-What-are-the-fees
GRAILED_COMM_RATE = 0.06
GRAILED_COMM_MIN = 1.99
# Stripe-onboarded international payments (Canada seller; US buyers are international)
# https://support.grailed.com/hc/en-us/articles/30299544492301-Does-Grailed-charge-a-payment-processing-fee
GRAILED_PP_RATE = 0.0499
GRAILED_PP_FIXED = 0.49

# eBay.ca, no Store, women's clothing (not athletic shoes): 13.6% FVF + $0.40 over $10
# FVF is on the total amount of the sale including sales tax. Official examples use 13% HST.
# https://www.ebay.ca/help/selling/fees-credits-invoices/selling-fees?id=4822
# Store clothing FVF is 12.7% (Basic/Premium/Anchor):
# https://www.ebay.ca/help/selling/fees-credits-invoices/selling-fees?id=4809
EBAY_HST = 0.13
EBAY_FVF_NOSTORE = 0.136
EBAY_FVF_STORE = 0.127
EBAY_PER_ORDER = 0.40  # orders over $10
# Insertion after the monthly free allotment. Clothing is not in Store "select categories".
# No Store: 250 free then $0.30. Basic: 1,000 free FP then $0.20.
# Premium: 10,000 free FP then $0.10. Anchor: 25,000 free FP then $0.05.
# At 500 listings/day the no-Store and Basic allotments are exhausted; include insertion in C.
EBAY_INSERTION = {
    "none": 0.30,
    "basic": 0.20,
    "premium": 0.10,  # $0 while under 10,000/month; use 0.10 once past that
    "anchor": 0.00,  # 25,000 free covers 500/day
}


def depop_p(c: float) -> float | None:
    if c > C_CAP + 1e-9: return None   # hard C cap 100 (Dec 10 4 PM)
    p = math.ceil((FLOOR + c) / 0.84 - 0.99) + 0.99
    while 0.84 * (p - 1) - c >= FLOOR:
        p -= 1
    while 0.84 * p - c < FLOOR:
        p += 1
    p = round(p, 2)
    return p if p <= DEPO_MAX + 1e-9 else None


def posh_pp(c: float) -> int | None:
    if c > C_CAP + 1e-9: return None   # hard C cap 100 (Dec 10 4 PM)
    pp = math.ceil((FLOOR + c) / 0.80 - 1e-9)
    return pp if pp <= POSH_MAX else None


def grailed_fees_usd(p: int) -> float:
    commission = max(GRAILED_COMM_RATE * p, GRAILED_COMM_MIN)
    processing = GRAILED_PP_RATE * p + GRAILED_PP_FIXED
    return commission + processing


def grailed_p(c: float) -> int | None:
    # Net CAD = (P_usd - fees_usd) * USD_CAD; require net CAD - C >= 15.
    # Assumes buyer-paid Grailed Label, so commission is on listing price only.
    for p in range(1, GRAILED_MAX + 1):
        net_cad = (p - grailed_fees_usd(p)) * USD_CAD
        if net_cad - c >= 15:
            return p
    return None


def ebay_p(c: float, store: str) -> float | None:
    fvf = EBAY_FVF_STORE if store != "none" else EBAY_FVF_NOSTORE
    insertion = EBAY_INSERTION[store]
    c_eff = c + insertion
    # Seller receives P; eBay takes fvf * (P * (1+HST)) + per-order fee.
    keep = 1 - fvf * (1 + EBAY_HST)
    p = 0.99
    while p <= EBAY_MAX + 1e-9:
        net = keep * p - EBAY_PER_ORDER
        if net - c_eff >= 15:
            return round(p, 2)
        p = round(p + 1.0, 2)
    return None


def whatnot_p(c: float, ship: float = 0.0, tax_rate: float = 0.0) -> float | None:
    # Seller net = P - 8%*P - 2.9%*(P + ship + tax_rate*P) - 0.30
    keep = 1 - WHATNOT_COMM_RATE - WHATNOT_PP_RATE * (1 + tax_rate)
    fixed = WHATNOT_PP_FIXED + WHATNOT_PP_RATE * ship
    p = 0.99
    while p <= WHATNOT_MAX + 1e-9:
        net = keep * p - fixed
        if net - c >= 15:
            return round(p, 2)
        p = round(p + 1.0, 2)
    return None


def fmt(v, kind: str) -> str:
    if v is None:
        return "SKIP"
    if kind == "int":
        return str(int(v))
    return f"{v:.2f}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Four-platform prices for cost C (CAD).")
    parser.add_argument("C", type=float, nargs="+", help="AliExpress qty-1 + shipping to Canada, CAD")
    parser.add_argument(
        "--whatnot-ship",
        type=float,
        default=0.0,
        help="Buyer-paid shipping (CAD) that Whatnot's 2.9%% processing also applies to (default 0)",
    )
    parser.add_argument(
        "--whatnot-tax-rate",
        type=float,
        default=0.0,
        help="Buyer sales-tax rate (e.g. 0.13) that Whatnot's 2.9%% processing also applies to (default 0)",
    )
    parser.add_argument(
        "--ebay-store",
        choices=sorted(EBAY_INSERTION),
        default="none",
        help="eBay Store tier (default: none, insertion $0.30 + 13.6%% FVF)",
    )
    args = parser.parse_args(argv)
    for c in args.C:
        pd, pp, pg, pe = depop_p(c), posh_pp(c), grailed_p(c), ebay_p(c, args.ebay_store)
        pw = whatnot_p(c, args.whatnot_ship, args.whatnot_tax_rate)
        print(f"C={c:.2f}")
        print(f"P_depop={fmt(pd, 'float')}")
        print(f"Pp_posh={fmt(pp, 'int')}")
        print(f"P_grailed={fmt(pg, 'int')}")
        print(f"P_ebay={fmt(pe, 'float')}")
        print(f"P_whatnot={fmt(pw, 'float')}")
        if len(args.C) > 1:
            print()
    return 0


if __name__ == "__main__":
    sys.exit(main())

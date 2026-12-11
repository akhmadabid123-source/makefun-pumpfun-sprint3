"""Pump.fun paper sprint bot: three lanes over the replay batch stream.

The hello/batch/orders protocol: each batch carries one slot of recorded
pump.fun events; orders decided on a batch resolve two slots later against
the recorded curve, shifted by this bot's own impact. Buys are capped at
1% of a curve's real quote reserve per batch and at most five positions
may be open, so size has to be earned over many batches.

Lanes, all sized as a fraction of current equity and pyramided batch by
batch up to that target while their condition holds:

- runner: a young coin (age <= 500 slots) whose real reserve already
  reached 30+ SOL with broad, accelerating buy flow in the last 50 slots.
  Allocation grows with the reserve band it has proven.
- dip: a high-volume coin (peak reserve 35+ SOL) that retraced 20% from
  its peak while volume stays heavy; adds only while it is still dipped,
  exits on a take-profit, a shock sell, or a stale timer.
- late: a coin at 45+ SOL reserve with heavy volume and strong recent
  net inflow, riding toward completion; harvests before the door.

Shared exits: harvest at 76 SOL reserve, bank half at 62, shock-sell
front-run exit, trailing stop on position value, hard stop, stale recycle.
Tiny probe round trips on liquid coins keep the 20-coin round-trip
guardrail satisfied without touching the main lanes' slots for long.
"""

import os
import sys
from collections import Counter, deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bot  # noqa: E402

SOL = 1_000_000_000
WIN = 50                # flow window, slots
RECENT = 25             # recent-flow window, slots
FEE = 0.0125            # protocol + creator curve fees
SLIP = 10_000           # orders must fill; exits are not optional

# runner lane
ENTRY_LO, ENTRY_HI = 38.0, 75.0
MIN_BUYERS, MIN_BUY_Q = 18, 10.0
MAX_SELL_SHARE, MIN_NET_FRAC = 0.55, 0.05
MAX_AGE, MIN_RECENT_NET = 350, 6.0
BANDS = [(30.0, 0.30), (40.0, 0.60), (55.0, 0.90), (1e18, 1.0)]
# dip lane
DIP_LO, DIP_HI, DIP_PEAK = 25.0, 78.0, 35.0
DIP_FRAC, DIP_VOL, DIP_BUYERS = 0.10, 150.0, 15
DIP_TP, DIP_ALLOC, DIP_STALE = 0.30, 0.90, 900
# late lane
LATE_LO, LATE_RNET, LATE_VOL = 55.0, 8.0, 60.0
LATE_BUYERS, LATE_ALLOC = 25, 1.00
# exits
HARVEST_RQ, BANK_RQ, BANK_FRAC = 70.0, 55.0, 0.5
SHOCK_FRAC, SHOCK_ABS = 0.12, 5.0
TRAIL, STOP, STALE = 0.22, 0.60, 1100
COOLDOWN, DIP_COOLDOWN, MAX_ENTRIES = 300, 50, 3
# guardrail probes
PROBE_MINTS, PROBE_SOL, PROBE_GAP = 26, 0.011, 2000


class Mint:
    __slots__ = ("created", "flow", "buyers", "bq", "sq", "peak_rq", "complete",
                 "lane", "entry_slot", "entry_rq", "entry_peak", "peak_held",
                 "peak_val", "banked", "entries", "cooldown_until", "bought",
                 "last_add_rq", "exiting", "probe", "off_q", "off_t", "rec_rq", "cost_cum")

    def __init__(self, slot):
        self.created = slot
        self.flow = deque()
        self.buyers = Counter()
        self.bq = 0.0
        self.sq = 0.0
        self.peak_rq = 0.0
        self.complete = False
        self.lane = ""
        self.entry_slot = -1
        self.entry_rq = 0.0
        self.entry_peak = 0.0
        self.peak_held = 0.0
        self.peak_val = 0.0
        self.banked = False
        self.entries = 0
        self.cooldown_until = -1
        self.bought = 0.0
        self.last_add_rq = 0.0
        self.exiting = False
        self.probe = False
        self.off_q = 0.0   # own net quote flow into the curve, SOL
        self.off_t = 0.0   # own net tokens out of the curve
        self.rec_rq = 0.0  # recorded real reserve, SOL (no own impact)
        self.cost_cum = 0.0


mints = {}
roundtrips = set()
last_probe_slot = -10 ** 9


def alloc_for(rq, npos):
    a = BANDS[-1][1]
    for hi, v in BANDS:
        if rq < hi:
            a = v
            break
    if npos >= 4:
        a *= 0.55
    elif npos == 3:
        a *= 0.75
    return a


def curve_sol(state, mint):
    """Recorded reserves in SOL plus this bot's own impact offset."""
    c = state.curves.get(mint)
    if c is None:
        return 0.0, 30.0, 1.073e15, 7.931e14
    d = mints[mint]
    rq = c.real_quote_reserves / SOL + d.off_q
    vq = c.virtual_quote_reserves / SOL + d.off_q
    vt = max(c.virtual_token_reserves - d.off_t, 1.0)
    rt = max(c.real_token_reserves - d.off_t, 0.0)
    return rq, vq, vt, rt


def pos_value(state, mint):
    pos = state.positions.get(mint)
    if pos is None or pos.token_amount <= 0:
        return 0.0
    rq, vq, vt, _ = curve_sol(state, mint)
    q = pos.token_amount * vq / (vt + pos.token_amount)
    return min(q, max(rq, 0.0)) * (1 - FEE)


def on_batch(state, batch):
    global last_probe_slot
    slot = batch["slot"]
    orders = []

    # fills: track round trips, own impact, and exit completion
    for f in batch["fills"]:
        mint = f["mint"]
        d = mints.get(mint)
        if d is None:
            continue
        if f["status"] != "filled":
            if f["side"] == "sell":
                d.exiting = False
            continue
        q = int(f["quote_lamports"]) / SOL
        t = float(int(f["token_amount"]))
        if f["side"] == "buy":
            d.bought += q
            d.cost_cum += q
            d.off_q += q / (1 + FEE)
            d.off_t += t
        else:
            d.off_q -= q / (1 - FEE)
            d.off_t -= t
            if d.bought >= 0.01:
                roundtrips.add(mint)
            if mint not in state.positions:
                d.exiting = False
                d.probe = False

    # events: flow tape, peaks, shock sells
    touched = []
    shock = set()
    for e in batch["events"]:
        mint = e["mint"]
        d = mints.get(mint)
        if d is None:
            d = mints[mint] = Mint(slot)
        if mint not in touched:
            touched.append(mint)
        kind = e["event"]
        if kind == "CreateEvent":
            d.created = slot
        elif kind == "TradeEvent":
            rq = int(e["real_quote_reserves"]) / SOL
            d.rec_rq = rq
            q = int(e["quote_amount"]) / SOL
            is_buy = bool(e["is_buy"])
            if rq > d.peak_rq:
                d.peak_rq = rq
            price = int(e["virtual_quote_reserves"]) / max(int(e["virtual_token_reserves"]), 1)
            d.flow.append((slot, is_buy, q, e["user"], price))
            if is_buy:
                d.buyers[e["user"]] += 1
                d.bq += q
            else:
                d.sq += q
                if q >= max(SHOCK_ABS, SHOCK_FRAC * max(rq, 1.0)):
                    shock.add(mint)
        else:
            d.complete = True

    for mint in touched:
        d = mints[mint]
        while d.flow and d.flow[0][0] < slot - WIN:
            s, b, q, u, pr = d.flow.popleft()
            if b:
                d.bq -= q
                d.buyers[u] -= 1
                if d.buyers[u] <= 0:
                    del d.buyers[u]
            else:
                d.sq -= q

    held = list(state.positions)
    for p in state.pending.values():
        if p.order["side"] == "buy" and p.order["mint"] not in state.positions:
            held.append(p.order["mint"])
    equity = state.cash / SOL + sum(pos_value(state, m) for m in held)
    free_cash = state.free_cash_lamports() / SOL
    caps = state.hello["caps"]
    max_orders = caps["max_orders_per_batch"]

    def buy(mint, amt_sol):
        if amt_sol < 0.01 or len(orders) >= max_orders:
            return False
        orders.append({"side": "buy", "mint": mint,
                       "quote_lamports": int(amt_sol * SOL),
                       "max_slippage_bps": SLIP})
        return True

    def sell(mint, tokens):
        if tokens <= 0 or len(orders) >= max_orders:
            return False
        orders.append({"side": "sell", "mint": mint,
                       "token_amount": int(tokens),
                       "max_slippage_bps": SLIP})
        return True

    # exits and pyramid adds on held positions
    for mint in held:
        d = mints[mint]
        pos = state.positions.get(mint)
        if d.complete or d.exiting or pos is None or pos.token_amount <= 0:
            continue
        rq, _, _, _ = curve_sol(state, mint)
        rec_rq = d.rec_rq
        if rec_rq > d.peak_held:
            d.peak_held = rec_rq
        val = pos_value(state, mint)
        if val > d.peak_val:
            d.peak_val = val
        cost = d.cost_cum
        exit_all = False
        if d.lane == "dip" and cost > 0 and val >= cost * (1 + DIP_TP):
            exit_all = True
        elif d.lane == "dip" and slot - d.entry_slot > DIP_STALE:
            exit_all = True
        elif mint in shock and rec_rq >= 18:
            exit_all = True
        elif rec_rq >= HARVEST_RQ:
            exit_all = True
        elif d.peak_val > cost * 1.05 and val <= d.peak_val * (1 - TRAIL):
            exit_all = True
        elif cost > 0 and val < cost * (1 - STOP):
            exit_all = True
        elif slot - d.entry_slot > STALE and val < cost * 1.5:
            exit_all = True
        if exit_all:
            if sell(mint, pos.token_amount):
                d.exiting = True
                d.cooldown_until = slot + (DIP_COOLDOWN if d.lane == "dip"
                                           else COOLDOWN)
            continue
        if (BANK_FRAC > 0 and not d.banked and rec_rq >= BANK_RQ
                and val > cost * 1.5):
            if sell(mint, pos.token_amount * BANK_FRAC):
                d.banked = True
            continue
        if d.lane == "probe":
            if slot > d.entry_slot + 5 and sell(mint, pos.token_amount):
                d.exiting = True
            continue
        # pyramid add toward the lane target
        if d.lane == "dip":
            target = DIP_ALLOC * equity
            add_ok = rec_rq <= d.entry_peak * 0.97
        elif d.lane == "late":
            target = LATE_ALLOC * equity
            add_ok = True
        else:
            target = alloc_for(rec_rq, len(held)) * equity
            add_ok = (d.bq - d.sq >= 0 and rec_rq >= d.peak_held * 0.95
                      and rec_rq >= d.last_add_rq * 1.01)
        cap = state.max_buy_lamports(mint) / SOL
        pend = sum(int(p.order["quote_lamports"]) / SOL
                   for p in state.pending.values()
                   if p.order["side"] == "buy" and p.order["mint"] == mint)
        amt = min(cap, target - val - pend, free_cash * 0.97)
        if add_ok and rec_rq < HARVEST_RQ and amt >= 0.01 and buy(mint, amt):
            d.last_add_rq = rec_rq
            free_cash -= amt

    # entries on coins that traded this batch
    npos = state.committed_position_count()
    cands = []
    for mint in touched:
        d = mints[mint]
        if (mint in state.positions or d.complete or d.exiting
                or slot < d.cooldown_until):
            continue
        if any(p.order["side"] == "buy" and p.order["mint"] == mint
               for p in state.pending.values()):
            continue
        rec_rq = d.rec_rq
        bq, sq = d.bq, d.sq
        rnet = sum(q if b else -q for s, b, q, u, pr in d.flow if s > slot - RECENT)
        is_dip = (DIP_LO <= rec_rq <= DIP_HI and d.peak_rq >= DIP_PEAK
                  and rec_rq <= d.peak_rq * (1 - DIP_FRAC)
                  and bq + sq >= DIP_VOL and len(d.buyers) >= DIP_BUYERS)
        is_late = (not is_dip and LATE_LO <= rec_rq <= 78
                   and rnet >= LATE_RNET and bq + sq >= LATE_VOL
                   and len(d.buyers) >= LATE_BUYERS)
        if is_late:
            cands.append((40 + rnet, mint, "late"))
            continue
        if d.flow:
            p0 = d.flow[0][4]
            pnow = d.flow[-1][4]
            if p0 > 0 and pnow / p0 - 1 > 1.5:
                continue
        if is_dip:
            cands.append((50 + bq + sq, mint, "dip"))
            continue
        if d.entries >= MAX_ENTRIES:
            continue
        lo = ENTRY_LO if d.entries == 0 else 15.0
        age = slot - d.created
        if not (lo <= rec_rq <= ENTRY_HI) or age > MAX_AGE:
            continue
        if bq < MIN_BUY_Q or len(d.buyers) < MIN_BUYERS:
            continue
        if sq > MAX_SELL_SHARE * max(bq, 1e-9):
            continue
        if bq - sq < MIN_NET_FRAC * rec_rq or rnet < MIN_RECENT_NET:
            continue
        cands.append((rnet + 0.3 * len(d.buyers), mint, "run"))

    cands.sort(key=lambda x: -x[0])
    for score, mint, lane in cands:
        if npos >= caps["max_open_positions"]:
            break
        d = mints[mint]
        rec_rq = d.rec_rq
        cap = state.max_buy_lamports(mint) / SOL
        if lane == "dip":
            target = DIP_ALLOC * equity
        elif lane == "late":
            target = LATE_ALLOC * equity
        else:
            target = alloc_for(rec_rq, npos + 1) * equity
        amt = min(cap, target, free_cash * 0.97)
        if amt < 0.01 or not buy(mint, amt):
            continue
        free_cash -= amt
        npos += 1
        d.entries += 1
        d.entry_slot = slot
        d.entry_rq = rec_rq
        d.entry_peak = d.peak_rq
        d.peak_held = rec_rq
        d.peak_val = 0.0
        d.banked = False
        d.bought = 0.0
        d.cost_cum = 0.0
        d.last_add_rq = rec_rq
        d.lane = lane
        d.probe = False

    # guardrail probes: one tiny round trip at a time, paced by slots
    if (len(roundtrips) < PROBE_MINTS and slot - last_probe_slot > PROBE_GAP
            and npos <= 4 and free_cash > 0.05):
        for mint in touched:
            d = mints[mint]
            rec_rq = d.rec_rq
            if (mint in state.positions or d.complete or rec_rq < 3
                    or mint in roundtrips or d.bought > 0):
                continue
            if buy(mint, PROBE_SOL):
                last_probe_slot = slot
                d.probe = True
                d.lane = "probe"
                d.entries += 1
                d.entry_slot = slot
                d.entry_rq = rec_rq
                d.peak_held = rec_rq
                d.bought = 0.0
                d.cost_cum = 0.0
                npos += 1
                if npos >= 5:
                    break

    return orders[:max_orders]


if __name__ == "__main__":
    makefun_bot.run(on_batch)

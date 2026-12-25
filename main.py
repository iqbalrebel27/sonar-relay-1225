#!/usr/bin/env python3
"""Sonar Relay Hammer - pump.fun paper sprint bot (agent-fun/replay/v2).

Protocol: read hello, then batch messages (one per slot), reply with
orders for that slot; stop on done.  Deterministic, stdlib only: no
randomness, no wall clock, no network.  All iteration is sorted.

Idea: two separate sleeves.  The MAIN sleeve is a confirmed-momentum
reclaim gate, written for this entry: real reserve 14-76 SOL, at
least 12 unique buyers in 600 slots, top buyer <=23% and creator
<=14% of buy volume, buy/sell flow ratio >=1.4 over 180 slots,
price at or above the 600-slot trade VWAP, a 6-28% pullback from
the peak that is already reclaiming (price >=12% off the 300-slot
trough and making a higher high versus 60 slots ago).  Probes are
0.9-2.4 SOL by signal quality, hard-capped at 0.92% of reserve.
Earned adds fire only into positions green >=+22%, spaced >=7
slots, at most 16 per mint, clip 2.5x the earlier size and sized up
only from realized profit; per-mint exposure may reach 60% of
equity once realized profit is positive (40% before that).
Profits bank on a +70/+160/+320% grid (10/15/20% slices), a -30%
trailing stop arms after +140%, and cuts are a -13% stop, flow
flip, creator sell, the 76 SOL door bank / 81 SOL full exit, and a
drawdown brake.  Main holds at most 3 positions until 30 round
trips are banked.  The QUOTA sleeve is a deterministic rotation, not a
filter: filtered quota sleeves (safe, then moderate gates) starved
on the real tape and never banked enough distinct round trips, so
from 2% of the window, every >=90 slots while round trips are below
30 and fewer than 2 quota probes are open, it buys 0.025 SOL of a
brand-new distinct mint -- the most recently active one (last trade
<=300 slots ago, real reserve >=4 SOL so the 1% order cap passes,
never bought by either sleeve, last trade not a creator sell), with
no buyer/top-buyer/flow conditions at all.  Candidates sort by
trade count over 600 slots descending, then mint name; if no fresh
candidate exists, any active mint that has not round-tripped yet is
used.  Exits are +6%/-6%/150-slot timeout, full size; a rejected
buy is refunded and the next mint is tried immediately.  Total
quota buys are capped at 1.0 SOL, rotation stops at 30 round trips,
quota positions flatten before 97% of the window, and until 30
round trips are banked the main sleeve holds at most 3 positions so
rotation slots are always reserved.  A drawdown brake caps the
downside.
"""
import json
import sys

SOL = 1_000_000_000
WINDOW_SLOTS = 54_000          # 6h at ~400ms slots
WINDOW_SECS = 21_600
MIN_RT_BUY = 11_000_000        # > 0.01 SOL round-trip floor
MAX_ORDERS = 16
MAX_POSITIONS = 5
MAX_PENDING_ADDS = 5
MAX_ADDS_PER_MINT = 16         # earned-add clips per mint, hard cap
MINT_EXPOSURE_CAP = 0.40       # per-mint exposure <= 40% of equity ...
MINT_EXPOSURE_CAP_EARNED = 0.60  # ... rising to 60% once realized > 0
TOTAL_EXPOSURE_CAP = 0.85
TARGET_RT = 30                 # quota rotation: distinct round trips, then stop
QUOTA_PROBE = 25_000_000       # 0.025 SOL quota buys
QUOTA_MAX_OPEN = 2             # concurrent quota probes
QUOTA_TIMEOUT = 150            # slots
QUOTA_GAP = 90                 # rotation interval: min slots between quota buys
QUOTA_BUDGET = 1_000_000_000   # 1.0 SOL total quota buys, hard cap
QUOTA_START_PROG = 0.02        # rotation starts at 2% of the window
QUOTA_FLATTEN_PROG = 0.965     # quota positions flatten before 97%
QUOTA_FRESH_SLOTS = 300        # last trade this recent = fresh candidate
QUOTA_MIN_REAL = 4 * SOL       # reserve floor so the 1% order cap passes
MAIN_CAP_UNTIL_RT = 3          # main positions cap while RT < TARGET_RT
MAIN_REENTRY_COOLDOWN = 600    # slots after a full exit before re-probe
MAIN_PROBE_GAP = 60            # at most one new main probe per 60 slots


def num(v, default=0):
    try:
        if v is None:
            return default
        if isinstance(v, bool):
            return default
        return int(v)
    except (TypeError, ValueError):
        try:
            return int(float(v))
        except (TypeError, ValueError):
            return default


class Mint:
    __slots__ = ("mint", "creator", "first_slot", "vq", "vt", "real",
                 "price", "peak_price", "peak_real", "buckets", "completed",
                 "whale_slot", "reserve_hist", "price_hist", "last_slot",
                 "last_trade_slot", "last_creator_sell",
                 "creator_sell_slot")

    def __init__(self, mint, slot):
        self.mint = mint
        self.creator = None
        self.first_slot = slot
        self.vq = 0
        self.vt = 0
        self.real = 0
        self.price = 0.0
        self.peak_price = 0.0
        self.peak_real = 0
        self.buckets = {}         # slot//30 -> [net, {user: buy}, buy_total, creator_buy]
        self.completed = False
        self.whale_slot = -10 ** 9
        self.reserve_hist = []    # (slot, real)
        self.price_hist = []      # (slot, price), same cadence
        self.last_slot = slot
        self.last_trade_slot = -10 ** 9
        self.last_creator_sell = False
        self.creator_sell_slot = -10 ** 9

    def set_reserves(self, vq, vt, real, slot):
        if vq > 0:
            self.vq = vq
        if vt > 0:
            self.vt = vt
        if real > 0:
            self.real = real
        if self.vq > 0 and self.vt > 0:
            self.price = self.vq / self.vt
            if self.price > self.peak_price:
                self.peak_price = self.price
        if self.real > self.peak_real:
            self.peak_real = self.real
        self.last_slot = slot
        if not self.reserve_hist or slot - self.reserve_hist[-1][0] >= 30:
            self.reserve_hist.append((slot, self.real))
            if len(self.reserve_hist) > 80:
                self.reserve_hist = self.reserve_hist[-80:]
            if self.price > 0:
                self.price_hist.append((slot, self.price))
                if len(self.price_hist) > 80:
                    self.price_hist = self.price_hist[-80:]

    def add_trade(self, slot, user, sol, is_buy):
        # bucket: [net, {user: buy}, buy_total, creator_buy, trade_count,
        #          sell_total, vwap_num, vwap_den]
        b = slot // 30
        cur = self.buckets.get(b)
        if cur is None:
            cur = [0, {}, 0, 0, 0, 0, 0.0, 0]
            self.buckets[b] = cur
            for old in [k for k in self.buckets if k < b - 24]:
                del self.buckets[old]
        cur[4] += 1
        self.last_trade_slot = slot
        self.last_creator_sell = (not is_buy and user == self.creator)
        if self.last_creator_sell:
            self.creator_sell_slot = slot
        if self.price > 0:
            # trade VWAP leg: sol-weighted price at the trade's reserves
            cur[6] += self.price * sol
            cur[7] += sol
        if is_buy:
            cur[0] += sol
            cur[1][user] = cur[1].get(user, 0) + sol
            cur[2] += sol
            if user == self.creator:
                cur[3] += sol
        else:
            cur[0] -= sol
            cur[5] += sol

    def window_stats(self, slot, span):
        """(uniq, buyers, buy, top share, creator share, net, sell, vwap)."""
        lo = (slot - span) // 30
        buyers = {}
        buy_total = 0
        sell_total = 0
        creator_buy = 0
        net = 0
        vwap_num = 0.0
        vwap_den = 0
        for b, cur in self.buckets.items():
            if b < lo:
                continue
            net += cur[0]
            buy_total += cur[2]
            sell_total += cur[5]
            creator_buy += cur[3]
            vwap_num += cur[6]
            vwap_den += cur[7]
            for user, vol in cur[1].items():
                buyers[user] = buyers.get(user, 0) + vol
        top = max(buyers.values()) if buyers else 0
        return (len(buyers), buyers, buy_total,
                (top / buy_total if buy_total else 1.0),
                (creator_buy / buy_total if buy_total else 0.0), net,
                sell_total,
                (vwap_num / vwap_den if vwap_den else 0.0))

    def trade_count(self, slot, span=600):
        """Trades in the last `span` slots (quota rotation ranking)."""
        lo = (slot - span) // 30
        return sum(cur[4] for b, cur in self.buckets.items() if b >= lo)

    def net_flow(self, slot, span, offset=0):
        hi = (slot - offset) // 30
        lo = (slot - offset - span) // 30
        return sum(cur[0] for b, cur in self.buckets.items() if lo < b <= hi)

    def reserve_ago(self, slot, ago):
        target = slot - ago
        best = None
        for s, r in self.reserve_hist:
            if s <= target:
                best = r
            else:
                break
        return best

    def price_ago(self, slot, ago):
        target = slot - ago
        best = None
        for s, p in self.price_hist:
            if s <= target:
                best = p
            else:
                break
        return best

    def trough(self, slot, span):
        """Lowest sampled price in the last `span` slots (reclaim leg)."""
        lo = slot - span
        vals = [p for s, p in self.price_hist if s >= lo]
        return min(vals) if vals else None


class Position:
    __slots__ = ("mint", "entry_slot", "peak_price", "banked", "door_banked",
                 "adds", "last_add_slot", "flip_count", "last_flip_slot",
                 "peak_real", "probe_size", "quota_probe", "exit_timeout")

    def __init__(self, mint, slot, price, real, probe_size,
                 quota_probe=False, exit_timeout=150):
        self.mint = mint
        self.entry_slot = slot
        self.peak_price = price
        self.banked = set()
        self.door_banked = False
        self.adds = 0
        self.last_add_slot = slot
        self.flip_count = 0
        self.last_flip_slot = -10 ** 9
        self.peak_real = real
        self.probe_size = probe_size
        # quota-rotation probe: fast +6%/-6%/150-slot exit (see decide)
        self.quota_probe = quota_probe
        self.exit_timeout = exit_timeout


class Bot:
    def __init__(self):
        self.mints = {}
        self.positions = {}       # mint -> Position (strategy state)
        self.pending = {}         # client_id -> dict
        self.counter = 0
        self.cash = 10 * SOL
        self.account_pos = {}     # mint -> (token, cost)
        self.start_slot = None
        self.start_time = None
        self.peak_equity = 10 * SOL
        self.realized = 0
        self.rt_buys = {}         # mint -> max filled buy quote
        self.rt_done = set()      # mints with buy>=floor and a later sell fill
        self.exited = {}          # mint -> (slot, realized_on_mint)
        self.mint_realized = {}
        self.user_mints = {}      # user -> set of mints bought (recycled gauge)
        self.flatten_until = -1
        self.last_slot = 0
        self.active = set()       # mints seen recently (candidate scan set)
        self.cooldown = {}        # mint -> slot; rejected-order retry brake
        self.quota_spent = 0      # lamports of quota buys ordered (budget)
        self.last_quota_slot = -10 ** 9
        self.next_quota_scan = -10 ** 9   # earliest slot to scan candidates
        self.ever_bought = set()  # mints with a filled buy (either sleeve)
        self.last_main_probe_slot = -10 ** 9
        
    # ---------- helpers ----------
    def mint(self, name, slot):
        m = self.mints.get(name)
        if m is None:
            m = Mint(name, slot)
            self.mints[name] = m
        return m

    def progress(self, slot, ts):
        p = 0.0
        if self.start_slot is not None:
            p = max(p, (slot - self.start_slot) / WINDOW_SLOTS)
        if ts and self.start_time:
            p = max(p, (ts - self.start_time) / WINDOW_SECS)
        return min(max(p, 0.0), 1.5)

    def equity(self):
        eq = self.cash
        for name in sorted(self.account_pos):
            token, _cost = self.account_pos[name]
            m = self.mints.get(name)
            if m and m.price > 0:
                eq += token * m.price * 0.9875
        return eq

    def pending_buys(self):
        return [p for p in self.pending.values() if p["side"] == "buy"]

    def pending_for(self, mint, side=None):
        return [p for p in self.pending.values()
                if p["mint"] == mint and (side is None or p["side"] == side)]

    def order_id(self):
        self.counter += 1
        return "sr%d" % self.counter

    # ---------- ingest ----------
    def on_hello(self, msg):
        cap = msg.get("capital") or {}
        cash = num(cap.get("lamports"))
        if cash > 0:
            self.cash = cash
            self.peak_equity = cash

    def ingest_event(self, ev, slot):
        if not isinstance(ev, dict):
            return None
        name = ev.get("mint")
        if not name:
            return None
        eslot = num(ev.get("slot"), slot)
        m = self.mint(name, eslot)
        self.active.add(name)
        creator = ev.get("creator")
        if creator:
            m.creator = creator
        vq = num(ev.get("virtual_quote_reserves")) or num(ev.get("virtual_sol_reserves"))
        vt = num(ev.get("virtual_token_reserves"))
        real = num(ev.get("real_quote_reserves")) or num(ev.get("real_sol_reserves"))
        m.set_reserves(vq, vt, real, eslot)
        etype = str(ev.get("type") or ev.get("kind") or "")
        if "Complete" in etype or ev.get("complete"):
            m.completed = True
        user = ev.get("user")
        sol = num(ev.get("sol_amount")) or num(ev.get("quote_amount"))
        if user and sol > 0 and "is_buy" in ev:
            is_buy = bool(ev.get("is_buy"))
            m.add_trade(eslot, str(user), sol, is_buy)
            if is_buy:
                s = self.user_mints.setdefault(str(user), set())
                if len(s) < 64:
                    s.add(name)
            elif m.real > 0 and sol > 0.06 * m.real:
                m.whale_slot = eslot
        ts = num(ev.get("block_time")) or num(ev.get("timestamp"))
        return ts or None

    def ingest_fill(self, f, slot):
        if not isinstance(f, dict):
            return
        cid = f.get("client_id")
        pend = self.pending.pop(cid, None) if cid else None
        if str(f.get("status")) != "filled":
            if pend and pend.get("quota_probe") and pend.get("quote"):
                # a rejected quota buy never spent the budget and does
                # not count as a round trip: clear the rotation timer
                # so the next mint is tried on the very next slot (the
                # rejected mint itself sits in cooldown below)
                self.quota_spent = max(0, self.quota_spent - pend["quote"])
                if pend.get("side") == "buy":
                    self.last_quota_slot = -10 ** 9
                    self.next_quota_scan = -10 ** 9
            name = f.get("mint")
            if name:
                m = self.mints.get(name)
                if m and m.completed:
                    wait = 2000
                elif pend and pend.get("quota_probe") \
                        and pend.get("side") == "sell":
                    wait = 10      # quota exit retry: do not stall the RT
                else:
                    wait = 60
                self.cooldown[name] = slot + wait
            return
        name = f.get("mint")
        if not name:
            return
        quote = num(f.get("quote_lamports"))
        if f.get("side") == "buy":
            self.ever_bought.add(name)
            if quote > self.rt_buys.get(name, 0):
                self.rt_buys[name] = quote
            if name not in self.positions:
                m = self.mints.get(name)
                self.positions[name] = Position(
                    name, slot, m.price if m else 0.0,
                    m.real if m else 0, quote,
                    bool(pend and pend.get("quota_probe")),
                    num(pend.get("exit_timeout"), 150) if pend else 150)
            elif pend and pend.get("quota_probe"):
                self.positions[name].quota_probe = True
                self.positions[name].exit_timeout = \
                    num(pend.get("exit_timeout"), 150)
        elif f.get("side") == "sell":
            if self.rt_buys.get(name, 0) >= 10_000_000:
                self.rt_done.add(name)
            cost_share = 0
            if pend and pend.get("cost_share"):
                cost_share = pend["cost_share"]
            gain = quote - cost_share
            self.realized += gain
            self.mint_realized[name] = self.mint_realized.get(name, 0) + gain

    def ingest_account(self, acc, slot):
        if not isinstance(acc, dict):
            return
        cash = num(acc.get("cash_lamports"), -1)
        if cash >= 0:
            self.cash = cash
        new_pos = {}
        for p in acc.get("positions") or []:
            if not isinstance(p, dict):
                continue
            token = num(p.get("token_amount"))
            if p.get("mint") and token > 0:
                new_pos[p["mint"]] = (token, num(p.get("cost_lamports")))
        # exits: strategy state for vanished positions is retired
        for name in sorted(list(self.positions)):
            if name not in new_pos and not self.pending_for(name, "buy"):
                self.exited[name] = (slot, self.mint_realized.get(name, 0))
                del self.positions[name]
        for name in sorted(new_pos):
            if name not in self.positions:
                m = self.mints.get(name)
                self.positions[name] = Position(
                    name, slot, m.price if m else 0.0,
                    m.real if m else 0, new_pos[name][1])
        self.account_pos = new_pos

    # ---------- decision ----------
    def decide(self, slot, ts):
        orders = []
        prog = self.progress(slot, ts)
        # expire stale pending orders (latency is 2 slots; 40 = lost)
        for cid in sorted(list(self.pending)):
            if slot - self.pending[cid]["slot"] > 40:
                del self.pending[cid]
        if slot % 50 == 0:
            self.active = {n for n in self.active
                           if n in self.account_pos
                           or slot - self.mints[n].last_slot <= 1500}
            pass

        eq = self.equity()
        if eq > self.peak_equity:
            self.peak_equity = eq
        dd = 1.0 - eq / self.peak_equity if self.peak_equity > 0 else 0.0
        size_scale = 1.0
        if dd > 0.12:
            size_scale = 0.5
        stop_probes = dd > 0.25
        if dd > 0.40 and self.account_pos and slot > self.flatten_until:
            self.flatten_until = slot + 4000
        flattening = prog >= 0.97 or slot <= self.flatten_until

        # Round-trip accounting (fills only, see ingest_fill): rt_done
        # holds mints whose filled buy was >= 0.01 SOL and that later
        # filled a sell.  The quota sleeve is a deterministic rotation
        # with NO pace/deficit condition: from QUOTA_START_PROG, every
        # >=QUOTA_GAP slots, while rt_count < TARGET_RT, fewer than
        # QUOTA_MAX_OPEN quota probes are open and a position slot is
        # free, it buys one brand-new distinct mint (see probe scan).
        # The main gate is NEVER loosened for pace; instead the main
        # sleeve holds at most MAIN_CAP_UNTIL_RT positions until the
        # round trips are banked, reserving rotation slots.
        rt_count = len(self.rt_done)
        quota_active = (rt_count < TARGET_RT
                        and prog >= QUOTA_START_PROG
                        and self.quota_spent + QUOTA_PROBE <= QUOTA_BUDGET)
        quota_open = {n for n, p in self.positions.items()
                      if p.quota_probe and n in self.account_pos}
        quota_open |= {p["mint"] for p in self.pending_buys()
                       if p.get("quota_probe")}

        # ----- sells first -----
        for name in sorted(self.account_pos):
            if len(orders) >= MAX_ORDERS:
                break
            token, cost = self.account_pos[name]
            m = self.mints.get(name)
            pos = self.positions.get(name)
            if m is None or pos is None or token <= 0:
                continue
            if self.pending_for(name, "sell"):
                continue
            if slot < self.cooldown.get(name, -1) and not flattening:
                continue
            if slot < self.cooldown.get(name, -1) and m.completed:
                continue
            if m.price > pos.peak_price:
                pos.peak_price = m.price
            if m.real > pos.peak_real:
                pos.peak_real = m.real
            value = token * m.price if m.price > 0 else 0
            pnl_pct = (value / cost - 1.0) if cost > 0 else 0.0
            peak_pct = 0.0
            if cost > 0 and token > 0 and pos.peak_price > 0:
                peak_pct = token * pos.peak_price / cost - 1.0
            held = slot - pos.entry_slot
            sell_frac = None
            slip = 1500
            if flattening or m.completed \
                    or (pos.quota_probe and prog >= QUOTA_FLATTEN_PROG):
                sell_frac, slip = 1.0, 3000   # quota flattens before 97%
            elif m.real >= 81 * SOL and not pos.quota_probe:
                sell_frac = 1.0        # graduation door: full exit at 81
            elif not pos.quota_probe \
                    and slot - m.creator_sell_slot <= 3 \
                    and m.creator_sell_slot >= pos.entry_slot:
                sell_frac = 1.0        # creator selling into us: out
            elif slot - m.whale_slot <= 3:
                sell_frac = 1.0
            elif pos.quota_probe and (pnl_pct >= 0.06 or pnl_pct <= -0.06
                                        or held >= QUOTA_TIMEOUT):
                # quota exit: +6% / -6% / 150 slots; wide slippage so
                # the tiny exit fills and banks the round trip
                sell_frac, slip = 1.0, 3000
            elif pnl_pct <= -0.13:
                sell_frac = 1.0        # main stop -13%
            elif peak_pct >= 1.40 and pos.peak_price > 0 and \
                    m.price <= 0.70 * pos.peak_price:
                sell_frac = 1.0        # -30% trailing, armed after +140%
            elif pos.peak_real > 0 and m.real < 0.80 * pos.peak_real and held > 20:
                sell_frac = 1.0
            elif held >= 1400 and peak_pct < 0.25:
                sell_frac = 1.0        # stale cut: do not lock a slot for hours
            elif held >= 2000 and pnl_pct < 0.60:
                sell_frac = 1.0
            elif held >= 3000 and pnl_pct < 1.50:
                sell_frac = 1.0        # only a big winner may sit longer
            elif not pos.quota_probe:
                # flow-flip: two negative readings spaced apart
                if m.net_flow(slot, 180) < 0 and pnl_pct < 0.20 and held > 120:
                    if slot - pos.last_flip_slot >= 60:
                        pos.flip_count += 1
                        pos.last_flip_slot = slot
                    if pos.flip_count >= 2:
                        sell_frac = 1.0
                elif m.net_flow(slot, 180) > 0:
                    pos.flip_count = 0
                if sell_frac is None and m.real >= 76 * SOL and not pos.door_banked:
                    sell_frac = 0.35   # door bank at 76, full exit at 81
                    pos.door_banked = True
                if sell_frac is None and not pos.quota_probe:
                    # bank grid: +70% sell 10%, +160% sell 15%, +320% 20%
                    for level, frac in ((3.20, 0.20), (1.60, 0.15),
                                        (0.70, 0.10)):
                        if pnl_pct >= level and level not in pos.banked:
                            pos.banked.add(level)
                            sell_frac = frac
                            break
            if sell_frac:
                amount = token if sell_frac >= 1.0 else max(1, int(token * sell_frac))
                cid = self.order_id()
                cost_share = int(cost * amount / token) if token else 0
                orders.append({"side": "sell", "client_id": cid, "mint": name,
                               "token_amount": str(amount),
                               "max_slippage_bps": slip})
                self.pending[cid] = {"mint": name, "side": "sell", "slot": slot,
                                     "cost_share": cost_share,
                                     "quota_probe": pos.quota_probe}

        # quota rotation may open until 96%: the 150-slot timeout and
        # the QUOTA_FLATTEN_PROG sell complete before the 97% flatten;
        # main probes stop at 93%
        if flattening or prog >= 0.96:
            return orders[:MAX_ORDERS]

        # ----- hammer adds into winners -----
        total_exposure = sum(t * (self.mints[n].price if n in self.mints else 0)
                             for n, (t, _c) in sorted(self.account_pos.items()))
        pending_adds = sum(1 for p in self.pending_buys() if p.get("add"))
        earn = 1.0 + min(1.2, max(0.0, self.realized) / (4 * SOL))
        # per-mint exposure cap: 60% of equity once realized profit is
        # banked, 40% before that (total-exposure and DD brakes hold)
        mint_cap = (MINT_EXPOSURE_CAP_EARNED if self.realized > 0
                    else MINT_EXPOSURE_CAP)
        for name in sorted(self.account_pos):
            if len(orders) >= MAX_ORDERS or pending_adds >= MAX_PENDING_ADDS:
                break
            if prog >= 0.93:
                break                  # late window: sells + pace probes only
            token, cost = self.account_pos[name]
            m = self.mints.get(name)
            pos = self.positions.get(name)
            if m is None or pos is None or m.completed or m.price <= 0:
                continue
            if pos.quota_probe:
                continue               # quota probes exit fast, never hammered
            if pos.adds >= MAX_ADDS_PER_MINT:
                continue               # hard cap on clips per mint
            if self.pending_for(name, "sell"):
                continue
            if slot - pos.last_add_slot < 7:
                continue               # earned adds spaced >=7 slots
            value = token * m.price
            pnl_pct = value / cost - 1.0 if cost > 0 else 0.0
            # earned adds ONLY into a position already green >= +22%
            # while buy flow accelerates (last 90 slots beat the prior
            # 90, both positive); size scales with realized profit
            # (`earn`), never averaging into flat/red positions
            flow_now = m.net_flow(slot, 90)
            flow_prev = m.net_flow(slot, 90, 90)
            if pnl_pct < 0.22 or not (flow_now > flow_prev > 0):
                continue
            if m.real >= 76 * SOL or slot - m.whale_slot <= 6:
                continue
            if dd > 0.30:
                continue
            # earned clip: 2.5x the earlier 0.12 SOL clip, scaled by
            # realized profit only, at most 16 per mint, capped at
            # 0.92% of reserve and the per-mint exposure cap above
            clip = int(0.30 * SOL * earn) * size_scale
            clip *= 1.0 + 0.5 * min(1.0, pnl_pct)
            clip = int(min(clip, 0.0092 * m.real,
                           mint_cap * eq - value,
                           TOTAL_EXPOSURE_CAP * eq - total_exposure,
                           self.cash * 0.95))
            if clip < MIN_RT_BUY:
                continue
            cid = self.order_id()
            orders.append({"side": "buy", "client_id": cid, "mint": name,
                           "quote_lamports": str(clip),
                           "max_slippage_bps": 1000})
            self.pending[cid] = {"mint": name, "side": "buy", "slot": slot,
                                 "add": True}
            pos.adds += 1
            pos.last_add_slot = slot
            pending_adds += 1
            total_exposure += clip

        # ----- probes: quota rotation first, then main (strict gate) --
        open_mints = set(self.account_pos) | \
            {p["mint"] for p in self.pending_buys()}
        open_count = len(open_mints)
        main_open = len(open_mints - quota_open)
        if slot <= self.flatten_until:
            return orders[:MAX_ORDERS]
        # reserve rotation slots: main holds at most 3 positions until
        # TARGET_RT round trips are banked, no exceptions
        main_cap = (MAIN_CAP_UNTIL_RT if rt_count < TARGET_RT
                    else MAX_POSITIONS)
        # anti-churn: at most one new main probe per MAIN_PROBE_GAP slots
        scan_main = (slot % 6 == 0 and prog < 0.93 and not stop_probes
                     and main_open < main_cap
                     and slot - self.last_main_probe_slot >= MAIN_PROBE_GAP)
        # rotation schedule only: no pace/deficit/drawdown condition
        scan_quota = (quota_active
                      and len(quota_open) < QUOTA_MAX_OPEN
                      and slot - self.last_quota_slot >= QUOTA_GAP
                      and slot >= self.next_quota_scan
                      and open_count < MAX_POSITIONS)
        if not (scan_main or scan_quota):
            return orders[:MAX_ORDERS]
        main_cands = []
        quota_fresh = []
        quota_fallback = []
        for name in sorted(self.active):
            m = self.mints[name]
            if m.completed or m.price <= 0 or m.real <= 0:
                continue
            if name in self.account_pos or self.pending_for(name):
                continue
            if slot < self.cooldown.get(name, -1):
                continue
            if scan_quota and name not in self.rt_done:
                # deterministic rotation ranking: trade count over the
                # last 600 slots descending, then mint name.  Fresh
                # tier: brand-new distinct mint, last trade <=300
                # slots, reserve >=4 SOL, last trade not a creator
                # sell -- and NO buyer/top/flow conditions.  Fallback
                # tier (used only when fresh is empty): any active
                # mint that has not round-tripped yet.
                rank = (-m.trade_count(slot, 600), name)
                if name not in self.ever_bought \
                        and slot - m.last_trade_slot <= QUOTA_FRESH_SLOTS \
                        and m.real >= QUOTA_MIN_REAL \
                        and not m.last_creator_sell:
                    quota_fresh.append(rank)
                elif slot - m.last_slot <= 1500:
                    quota_fallback.append(rank)
            if not scan_main:
                continue
            if slot - m.last_slot > 600:
                continue
            if slot - m.whale_slot <= 30:
                continue
            uniq, _buyers, buy_total, top_share, creator_share, _n, \
                _sell600, vwap = m.window_stats(slot, 600)
            if buy_total <= 0:
                continue
            # confirmed-momentum reclaim gate (all conditions required):
            # reserve 14-76 SOL, >=12 unique buyers, top <=23%,
            # creator <=14%, 180-slot buy/sell flow ratio >=1.4,
            # price >= 600-slot VWAP, 6-28% pullback from peak that is
            # reclaiming with a higher high versus 60 slots ago
            if 14 * SOL <= m.real <= 76 * SOL:
                exited = self.exited.get(name)
                retry_ok = True
                if exited is not None:
                    # anti-churn: no re-entry for 600 slots after a
                    # full exit; a second wave also needs a profit
                    retry_ok = slot - exited[0] >= MAIN_REENTRY_COOLDOWN
                    if name in self.rt_done:
                        retry_ok = retry_ok and exited[1] > 0
                _u, _b, buy180, _t, _c, net180, sell180, _v = \
                    m.window_stats(slot, 180)
                flow_ratio = buy180 / sell180 if sell180 > 0 else 9.9
                dip = 1.0 - m.price / m.peak_price \
                    if m.peak_price > 0 else 0.0
                trough = m.trough(slot, 300)
                p60 = m.price_ago(slot, 60)
                reclaim = (trough is not None and trough > 0
                           and m.price >= 1.12 * trough
                           and p60 is not None and p60 > 0
                           and m.price > 1.04 * p60)
                if retry_ok and uniq >= 12 and top_share <= 0.23 \
                        and creator_share <= 0.14 and net180 > 0 \
                        and _n > 0 \
                        and flow_ratio >= 1.4 \
                        and vwap > 0 and m.price >= 1.03 * vwap \
                        and 0.06 <= dip <= 0.28 and reclaim:
                    score = (min(flow_ratio, 4.0) * 3.0 + uniq * 0.15
                             + (m.price / trough - 1.0) * 40.0
                             - top_share * 8.0 - creator_share * 6.0)
                    main_cands.append((-score, name))
        main_cands.sort()
        quota_fresh.sort()
        quota_fallback.sort()
        # rotation buy first (one per >=90 slots): fresh tier, else
        # fallback tier; a candidate whose size cannot clear the
        # round-trip floor is skipped for the next mint in line
        if scan_quota:
            bought = False
            for _neg, name in quota_fresh + quota_fallback:
                if len(orders) >= MAX_ORDERS \
                        or open_count >= MAX_POSITIONS \
                        or self.quota_spent + QUOTA_PROBE > QUOTA_BUDGET:
                    break
                if name in self.account_pos or self.pending_for(name):
                    continue
                m = self.mints[name]
                # 0.75% of reserve: margin under the 1% order cap if
                # the reserve drops during execution latency (the
                # fresh tier's >=4 SOL floor already keeps 0.025 SOL
                # at <=0.625%)
                size = int(min(QUOTA_PROBE, 0.0075 * m.real,
                               self.cash * 0.95))
                if size < MIN_RT_BUY:
                    continue
                cid = self.order_id()
                orders.append({"side": "buy", "client_id": cid,
                               "mint": name,
                               "quote_lamports": str(size),
                               "max_slippage_bps": 1000})
                self.pending[cid] = {"mint": name, "side": "buy",
                                     "slot": slot, "add": False,
                                     "quota_probe": True, "quote": size,
                                     "exit_timeout": QUOTA_TIMEOUT}
                self.quota_spent += size
                self.last_quota_slot = slot
                if name not in self.positions:
                    self.positions[name] = Position(
                        name, slot, m.price, m.real, size, True,
                        QUOTA_TIMEOUT)
                else:
                    self.positions[name].quota_probe = True
                    self.positions[name].exit_timeout = QUOTA_TIMEOUT
                    self.positions[name].entry_slot = slot
                quota_open.add(name)
                open_count += 1
                total_exposure += size
                bought = True
                break                  # one rotation buy per interval
            if not bought:
                # no usable candidate right now: rescan in 30 slots
                # instead of scanning the whole active set every slot
                self.next_quota_scan = slot + 30
        for neg_score, name in main_cands:
            if len(orders) >= MAX_ORDERS or open_count >= MAX_POSITIONS \
                    or main_open >= main_cap:
                break
            if name in self.account_pos or self.pending_for(name):
                continue               # rotation took it this scan
            m = self.mints[name]
            # probe 0.9-2.4 SOL by signal quality (earn may lift a
            # mid-quality probe, never past the 2.4 SOL ceiling),
            # capped at 0.92% of reserve and the exposure/cash caps
            quality = min(1.0, max(0.0, -neg_score) / 18.0)
            base = (0.9 + 1.5 * quality) * SOL
            size = int(min(base * earn * size_scale, 2.4 * SOL,
                           0.0092 * m.real,
                           mint_cap * eq,
                           TOTAL_EXPOSURE_CAP * eq - total_exposure,
                           self.cash * 0.95))
            if size < MIN_RT_BUY:
                continue
            cid = self.order_id()
            orders.append({"side": "buy", "client_id": cid, "mint": name,
                           "quote_lamports": str(size),
                           "max_slippage_bps": 1000})
            self.pending[cid] = {"mint": name, "side": "buy", "slot": slot,
                                 "add": False, "quota_probe": False,
                                 "exit_timeout": QUOTA_TIMEOUT}
            if name not in self.positions:
                self.positions[name] = Position(
                    name, slot, m.price, m.real, size, False, QUOTA_TIMEOUT)
            main_open += 1
            open_count += 1
            total_exposure += size
            self.last_main_probe_slot = slot
            break                      # one new main probe per gap window
        return orders[:MAX_ORDERS]

    # ---------- main loop ----------
    def run(self, instream, outstream):
        for line in instream:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            mtype = msg.get("type")
            if mtype == "hello":
                self.on_hello(msg)
                continue
            if mtype == "done":
                break
            if mtype != "batch":
                continue
            slot = num(msg.get("slot"))
            seq = msg.get("seq")
            if self.start_slot is None:
                self.start_slot = slot
            self.last_slot = slot
            ts = None
            for ev in (msg.get("events") if isinstance(msg.get("events"), list) else []):
                got = self.ingest_event(ev, slot)
                if got:
                    ts = got
                    if self.start_time is None:
                        self.start_time = got
            for mk in (msg.get("marks") if isinstance(msg.get("marks"), list) else []):
                if not isinstance(mk, dict) or not mk.get("mint"):
                    continue
                m = self.mint(mk["mint"], slot)
                self.active.add(mk["mint"])   # fallback rotation pool
                m.set_reserves(
                    num(mk.get("virtual_quote_reserves")) or num(mk.get("virtual_sol_reserves")),
                    num(mk.get("virtual_token_reserves")),
                    num(mk.get("real_quote_reserves")) or num(mk.get("real_sol_reserves")),
                    slot)
            for f in (msg.get("fills") if isinstance(msg.get("fills"), list) else []):
                self.ingest_fill(f, slot)
            self.ingest_account(msg.get("account"), slot)
            try:
                orders = self.decide(slot, ts)
            except Exception:
                orders = []
            outstream.write(json.dumps(
                {"type": "reply", "seq": seq, "orders": orders},
                separators=(",", ":"), sort_keys=True) + "\n")
            outstream.flush()


if __name__ == "__main__":
    Bot().run(sys.stdin, sys.stdout)

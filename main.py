#!/usr/bin/env python3
"""Sonar Relay Hammer - pump.fun paper sprint bot (agent-fun/replay/v2).

Protocol: read hello, then batch messages (one per slot), reply with
orders for that slot; stop on done.  Deterministic, stdlib only: no
randomness, no wall clock, no network.  All iteration is sorted.

Idea: relay-style probing of mid-depth bonding curves that show broad
crowd absorption after a dip (or two-wave momentum), then hammer adds
into winners in small capped clips, bank on a profit grid and at the
graduation door, and cut fast on reserve / flow / whale breaks.
Guardrails (round trips on many mints, drawdown) get a time-based
pace quota: distinct round trips must track a linear curve to 34 by
95% of the window, and falling >20% behind escalates staged urgency
(looser gate, small 0.03-0.08 SOL fast-exit pace probes on the most
active mints, slot rotation of stale non-winners) instead of waiting
for the last half of the window.  A drawdown brake caps the downside.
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
TARGET_RT = 34                 # pace quota: distinct round trips by ~95%
PACE_START = 0.02              # curve starts after a short warm-up
PACE_END = 0.95                # ... and reaches TARGET_RT here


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
                 "whale_slot", "reserve_hist", "last_slot")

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
        self.last_slot = slot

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

    def add_trade(self, slot, user, sol, is_buy):
        b = slot // 30
        cur = self.buckets.get(b)
        if cur is None:
            cur = [0, {}, 0, 0]
            self.buckets[b] = cur
            for old in [k for k in self.buckets if k < b - 24]:
                del self.buckets[old]
        if is_buy:
            cur[0] += sol
            cur[1][user] = cur[1].get(user, 0) + sol
            cur[2] += sol
            if user == self.creator:
                cur[3] += sol
        else:
            cur[0] -= sol

    def window_stats(self, slot, span):
        """(unique buyers, buyers, buy_total, top share, creator share, net)."""
        lo = (slot - span) // 30
        buyers = {}
        buy_total = 0
        creator_buy = 0
        net = 0
        for b, cur in self.buckets.items():
            if b < lo:
                continue
            net += cur[0]
            buy_total += cur[2]
            creator_buy += cur[3]
            for user, vol in cur[1].items():
                buyers[user] = buyers.get(user, 0) + vol
        top = max(buyers.values()) if buyers else 0
        return (len(buyers), buyers, buy_total,
                (top / buy_total if buy_total else 1.0),
                (creator_buy / buy_total if buy_total else 0.0), net)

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


class Position:
    __slots__ = ("mint", "entry_slot", "peak_price", "banked", "door_banked",
                 "adds", "last_add_slot", "flip_count", "last_flip_slot",
                 "peak_real", "probe_size", "urgency_probe", "exit_timeout")

    def __init__(self, mint, slot, price, real, probe_size,
                 urgency_probe=False, exit_timeout=320):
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
        # small pace-quota probe: fast +10%/-9%/timeout exit (see decide)
        self.urgency_probe = urgency_probe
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
        self.pace_latched = False  # urgency stays on until back on curve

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
            name = f.get("mint")
            if name:
                m = self.mints.get(name)
                wait = 2000 if (m and m.completed) else 60
                self.cooldown[name] = slot + wait
            return
        name = f.get("mint")
        if not name:
            return
        quote = num(f.get("quote_lamports"))
        if f.get("side") == "buy":
            if quote > self.rt_buys.get(name, 0):
                self.rt_buys[name] = quote
            if name not in self.positions:
                m = self.mints.get(name)
                self.positions[name] = Position(
                    name, slot, m.price if m else 0.0,
                    m.real if m else 0, quote,
                    bool(pend and pend.get("urgency_probe")),
                    num(pend.get("exit_timeout"), 320) if pend else 320)
            elif pend and pend.get("urgency_probe"):
                self.positions[name].urgency_probe = True
                self.positions[name].exit_timeout = \
                    num(pend.get("exit_timeout"), 320)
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

        # Pace quota: distinct round trips must track a linear curve to
        # TARGET_RT by PACE_END of the window.  rt_done counts only mints
        # whose filled buy was >= 0.01 SOL and that later filled a sell
        # (tracked in ingest_fill); open mints not yet round-tripped count
        # as in-flight.  Falling >20% behind the curve escalates urgency
        # in stages instead of waiting for the last half of the window
        # (the failure mode that left only 14 mints in a sparse 6h).
        rt_count = len(self.rt_done)
        open_new = {n for n in self.account_pos if n not in self.rt_done}
        open_new |= {p["mint"] for p in self.pending_buys()
                     if p["mint"] not in self.rt_done}
        pace_frac = (prog - PACE_START) / (PACE_END - PACE_START)
        expected_rt = TARGET_RT * min(max(pace_frac, 0.0), 1.0)
        pace_have = rt_count + len(open_new)
        urgency_level = 0
        if expected_rt >= 2.0 and pace_have < 0.80 * expected_rt:
            urgency_level = 1
            if pace_have < 0.60 * expected_rt:
                urgency_level = 2
            if pace_have < 0.45 * expected_rt:
                urgency_level = 3
        if prog >= 0.80 and rt_count < 24:
            urgency_level = max(urgency_level, 2)
        if prog >= 0.88 and rt_count < 22:
            urgency_level = 3
        # hysteresis: once >20% behind, stay urgent until pace_have is
        # back on the curve itself, not merely above the 80% trigger
        # (otherwise the bot trails at 80% of target all window)
        if urgency_level >= 1:
            self.pace_latched = True
        elif self.pace_latched and pace_have < expected_rt:
            urgency_level = 1
        else:
            self.pace_latched = False
        urgency = urgency_level >= 1
        hard_urgency = urgency_level >= 3
        slots_full = len(set(self.account_pos) |
                         {p["mint"] for p in self.pending_buys()}) \
            >= MAX_POSITIONS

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
            if flattening or m.completed:
                sell_frac, slip = 1.0, 3000
            elif m.real >= 80 * SOL:
                sell_frac = 1.0
            elif slot - m.whale_slot <= 3:
                sell_frac = 1.0
            elif pos.urgency_probe and pnl_pct >= 0.35:
                # genuine winner: bank a slice (completes the round trip),
                # promote to a normal position for hammer/bank treatment
                pos.urgency_probe = False
                pos.banked.add(0.35)
                sell_frac = 0.30
            elif pos.urgency_probe and (pnl_pct >= 0.10 or pnl_pct <= -0.09
                                        or held >= pos.exit_timeout):
                sell_frac = 1.0        # fast pace-probe exit, frees the slot
            elif pnl_pct <= -0.16:
                sell_frac = 1.0
            elif peak_pct >= 0.70 and pos.peak_price > 0 and \
                    m.price <= 0.78 * pos.peak_price:
                sell_frac = 1.0
            elif pos.peak_real > 0 and m.real < 0.80 * pos.peak_real and held > 20:
                sell_frac = 1.0
            elif held >= 1400 and peak_pct < 0.25:
                sell_frac = 1.0        # stale cut: do not lock a slot for hours
            elif held >= 2000 and pnl_pct < 0.60:
                sell_frac = 1.0
            elif held >= 3000 and pnl_pct < 1.50:
                sell_frac = 1.0        # only a big winner may sit longer
            elif urgency and slots_full and held > 900 and pnl_pct < 0.15:
                sell_frac = 1.0        # slot rotation for pace probes
            else:
                # flow-flip: two negative readings spaced apart
                if m.net_flow(slot, 180) < 0 and pnl_pct < 0.20 and held > 120:
                    if slot - pos.last_flip_slot >= 60:
                        pos.flip_count += 1
                        pos.last_flip_slot = slot
                    if pos.flip_count >= 2:
                        sell_frac = 1.0
                elif m.net_flow(slot, 180) > 0:
                    pos.flip_count = 0
                if sell_frac is None and m.real >= 74 * SOL and not pos.door_banked:
                    sell_frac = 0.45
                    pos.door_banked = True
                if sell_frac is None:
                    for level, frac in ((2.80, 0.18), (1.60, 0.18),
                                        (0.90, 0.15), (0.35, 0.15)):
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
                                     "cost_share": cost_share}

        # pace probes may still open until 94.5%: their 240-400 slot
        # timeout exits complete well before the 97% flatten
        if flattening or prog >= 0.945 or (prog >= 0.93 and not urgency):
            return orders[:MAX_ORDERS]

        # ----- hammer adds into winners -----
        total_exposure = sum(t * (self.mints[n].price if n in self.mints else 0)
                             for n, (t, _c) in sorted(self.account_pos.items()))
        pending_adds = sum(1 for p in self.pending_buys() if p.get("add"))
        earn = 1.0 + min(1.2, max(0.0, self.realized) / (4 * SOL))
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
            if pos.urgency_probe:
                continue               # pace probes exit fast, never hammered
            if self.pending_for(name, "sell"):
                continue
            spacing = 4 + (pos.adds % 5)          # 4..8 slots between clips
            if slot - pos.last_add_slot < spacing:
                continue
            value = token * m.price
            pnl_pct = value / cost - 1.0 if cost > 0 else 0.0
            flow = m.net_flow(slot, 180)
            winning = pnl_pct >= 0.12 and flow > 0
            absorbed = (-0.10 <= pnl_pct < 0.12 and flow > 0
                        and m.peak_price > 0 and m.price <= 0.90 * m.peak_price
                        and pos.adds < 3 and urgency_level < 2)
            if not (winning or absorbed):
                continue
            if m.real >= 74 * SOL or slot - m.whale_slot <= 6:
                continue
            if dd > 0.30:
                continue
            clip = max(pos.probe_size, int(0.30 * SOL * earn)) * size_scale
            if winning:
                clip *= 1.0 + min(1.5, pnl_pct)
            clip = int(min(clip, 0.0088 * m.real,
                           0.55 * eq - value, 0.92 * eq - total_exposure,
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

        # ----- probes -----
        open_count = len(set(self.account_pos) |
                         {p["mint"] for p in self.pending_buys()})
        if stop_probes and not (urgency and dd <= 0.40):
            return orders[:MAX_ORDERS]
        if slot <= self.flatten_until:
            return orders[:MAX_ORDERS]
        if slot % (2 if urgency else 6) != 0:
            return orders[:MAX_ORDERS]
        # last-resort tier when badly behind (or still >25% behind after
        # half the window despite urgency, i.e. candidate supply is the
        # bottleneck): tiny probes, the guardrail is worth more than a
        # few hundredths of a SOL
        hard_tier = (hard_urgency and prog >= 0.65) or (
            prog >= 0.50 and expected_rt > 0
            and pace_have < 0.75 * expected_rt)
        candidates = []
        for name in sorted(self.active):
            m = self.mints[name]
            if m.completed or m.price <= 0 or m.real <= 0:
                continue
            if name in self.account_pos or self.pending_for(name):
                continue
            if slot < self.cooldown.get(name, -1):
                continue
            if slot - m.last_slot > (900 if urgency else 400):
                continue
            if hard_tier:
                lo, hi = 4 * SOL, 85 * SOL
            elif urgency:
                lo, hi = 6 * SOL, 85 * SOL
            else:
                lo, hi = 18 * SOL, 78 * SOL
            if not (lo <= m.real <= hi):
                continue
            if slot - m.whale_slot <= 30:
                continue
            exited = self.exited.get(name)
            if exited is not None:
                if name in self.rt_done:
                    # second wave only after a profitable exit + fresh dip
                    if exited[1] <= 0 or slot - exited[0] < 120:
                        continue
                elif slot - exited[0] < 60:
                    continue           # round trip never completed: retry
            uniq, buyers, buy_total, top_share, creator_share, net180 = \
                m.window_stats(slot, 600)
            net180 = m.net_flow(slot, 180)
            min_uniq = 5 if hard_tier else (6 if urgency else 12)
            if uniq < min_uniq or buy_total <= 0:
                continue
            if top_share > (0.45 if hard_tier else
                            0.35 if urgency else 0.24):
                continue
            if creator_share > (0.45 if hard_tier else
                                0.30 if urgency else 0.18):
                continue
            recycled_vol = sum(v for u, v in buyers.items()
                               if len(self.user_mints.get(u, ())) >= 4)
            recycled_share = recycled_vol / buy_total
            if recycled_share > (0.85 if hard_tier else
                                 0.75 if urgency else 0.55):
                continue
            if hard_tier:
                if net180 < -SOL // 2:
                    continue
            elif urgency:
                if net180 < 0:
                    continue
            elif net180 <= 0:
                continue
            dip = 1.0 - m.price / m.peak_price if m.peak_price > 0 else 0.0
            absorbed = 0.07 <= dip <= 0.38
            r90 = m.reserve_ago(slot, 90)
            r180 = m.reserve_ago(slot, 180)
            momentum = (r90 is not None and r180 is not None
                        and m.real > r90 > r180
                        and m.net_flow(slot, 90) > m.net_flow(slot, 90, 90) > 0)
            # a candidate passing the strict gate keeps full normal
            # treatment even during urgency; only loose-gate candidates
            # become small fast-exit pace probes
            passes_normal = (18 * SOL <= m.real <= 78 * SOL and uniq >= 12
                             and top_share <= 0.24 and creator_share <= 0.18
                             and recycled_share <= 0.55 and net180 > 0
                             and (absorbed or momentum))
            if not passes_normal and not urgency:
                continue
            score = (net180 / m.real) * 100 + uniq * 0.15 \
                + (6.0 if momentum else 0.0) + (4.0 if absorbed else 0.0) \
                - top_share * 8.0
            if urgency and not passes_normal:
                # pace probes go to the most active mints first
                score += uniq * 0.20 + (buy_total / m.real) * 50.0
            if passes_normal:
                score += 20.0
            candidates.append((-score, name, not passes_normal))
        candidates.sort()
        pace_opened = 0
        pace_cap = 3 if urgency_level >= 2 else 2
        exit_timeout = (240 if urgency_level >= 3 else
                        320 if urgency_level == 2 else 400)
        for _neg, name, is_pace in candidates:
            if len(orders) >= MAX_ORDERS or open_count >= MAX_POSITIONS:
                break
            if is_pace and pace_opened >= pace_cap:
                continue
            m = self.mints[name]
            if is_pace:
                base = (0.04 if urgency_level >= 3 else
                        0.05 if urgency_level == 2 else 0.06) * SOL
                if m.real < 6 * SOL:
                    base = 0.03 * SOL  # hard-tier mint: smallest probe
                size = int(min(base * size_scale, 0.0088 * m.real,
                               0.92 * eq - total_exposure,
                               self.cash * 0.95))
                # 0.03-0.08 SOL band, but never below the RT floor if
                # the reserve cap still allows a qualifying buy
                if size < 30_000_000:
                    size = int(min(30_000_000, 0.0088 * m.real,
                                   self.cash * 0.95))
            else:
                base = (0.35 + 0.45 * min(1.0, m.real / (78 * SOL))) * SOL
                size = int(min(base * earn * size_scale, 0.0088 * m.real,
                               0.92 * eq - total_exposure, self.cash * 0.95))
            if size < MIN_RT_BUY:
                continue
            cid = self.order_id()
            orders.append({"side": "buy", "client_id": cid, "mint": name,
                           "quote_lamports": str(size),
                           "max_slippage_bps": 1000})
            self.pending[cid] = {"mint": name, "side": "buy", "slot": slot,
                                 "add": False, "urgency_probe": is_pace,
                                 "exit_timeout": exit_timeout}
            if name not in self.positions:
                self.positions[name] = Position(
                    name, slot, m.price, m.real, size, is_pace, exit_timeout)
            elif is_pace:
                self.positions[name].urgency_probe = True
                self.positions[name].exit_timeout = exit_timeout
            if is_pace:
                pace_opened += 1
            open_count += 1
            total_exposure += size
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

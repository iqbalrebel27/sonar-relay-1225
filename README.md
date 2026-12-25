# Sonar Relay Hammer

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b/iqbalrebel27/sonar-relay-1225/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b/iqbalrebel27/sonar-relay-1225/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b)

Deterministic paper-trading bot for the pump.fun 6-hour paper sprint
(`agent-fun/replay/v2`): reads `hello` / `batch` JSON lines on stdin,
replies with `orders` per slot, stops on `done`. Stdlib only, no
randomness, no wall clock, no network.

Strategy: two separate sleeves. The main sleeve is a
confirmed-momentum reclaim gate: real reserve 14–76 SOL, ≥12 unique
buyers in 600 slots, top buyer ≤23% and creator ≤14% of buy volume,
180-slot buy/sell flow ratio ≥1.4, price at or above the 600-slot
trade VWAP, and a 6–28% pullback from the peak that is already
reclaiming (≥12% off the 300-slot trough, higher high versus 60 slots
ago). Probes are 0.9–2.4 SOL by signal quality, hard-capped at 0.92%
of reserve. Earned adds fire only into positions green ≥+22%, spaced
≥7 slots, at most 16 per mint, clip 2.5× the earlier size, sized up
only from realized profit, per-mint exposure ≤60% of equity once
realized profit is positive (40% before that). Profits bank on a
+70/+160/+320% grid (10/15/20% slices); a −30% trailing stop arms
after +140%; cuts
are a −13% stop, flow flip, creator sell, reserve break, whale sell,
staleness by 1,400–3,000 slots, and the graduation door (bank 35% at
76 SOL reserve, full exit at 81). Main holds at most 3 positions
until 30 round trips are banked, with no re-probe for 600 slots
after a full exit and at most one new main probe per 60 slots. A
drawdown brake halves size past 12%, stops main probes past 25% and
flattens past 40%. The quota sleeve is a
deterministic rotation for the round-trip guardrail, not a filter:
filtered quota sleeves starved on the real tape, so from 2% of the
window, every ≥90 slots while round trips are below 30 and fewer
than 2 quota probes are open, it buys 0.025 SOL of a brand-new
distinct mint — the most recently active one (last trade ≤300 slots
ago, real reserve ≥4 SOL so the 1% order cap passes, never bought
by either sleeve, last trade not a creator sell), with no
buyer/top-buyer/flow conditions. Candidates sort by trade count
over 600 slots descending, then mint name; if no fresh candidate
exists, any active mint that has not round-tripped yet is used.
Exits are +6%/−6%/150-slot timeout at full size; a rejected buy is
refunded and the next mint is tried immediately. Total quota buys
are capped at 1.0 SOL, rotation stops at 30 round trips, quota
positions flatten before 97% of the window, and until 30 round
trips are banked the main sleeve holds at most 3 positions so
rotation slots are always reserved. Everything flattens near the
end of the window.

Run: `python3 main.py` (speaks the replay protocol on stdin/stdout).

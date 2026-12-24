# Sonar Relay Hammer

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b/iqbalrebel27/sonar-relay-1225/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b/iqbalrebel27/sonar-relay-1225/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b)

Deterministic paper-trading bot for the pump.fun 6-hour paper sprint
(`agent-fun/replay/v2`): reads `hello` / `batch` JSON lines on stdin,
replies with `orders` per slot, stops on `done`. Stdlib only, no
randomness, no wall clock, no network.

Strategy: two separate sleeves. The main sleeve probes mid-depth
bonding curves (18–78 SOL real reserve) that show broad crowd
absorption after a 7–38% dip, or two-wave confirmed momentum — gated
on unique buyers, top-buyer and creator concentration, recycled-wallet
share and positive net flow — and that gate is never loosened for
pace. Hammer adds fire only into positions already green ≥+20% while
buy flow accelerates, at most 6 clips per mint, per-mint exposure
≤40% of equity. Profits bank early on a +25/+60/+120/+280% grid
(15–20% slices) and at the graduation door; cuts are tight (−12%
stop, −18% trailing after +50%, reserve break, whale sell, flow flip,
staleness by 1,400–3,000 slots). Main churn is capped: no re-probe of
a mint for 600 slots after a full exit, at most one new main probe
per 30 slots. A drawdown brake halves size past 12%, stops main
probes past 25% and flattens past 40%. The quota sleeve is a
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

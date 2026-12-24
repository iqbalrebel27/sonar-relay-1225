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
probes past 25% and flattens past 40%. The quota sleeve is a tiny
separate insurance book for the round-trip guardrail, running from
the start on an early pace curve: 0.03 SOL probes, max 3 open, at
least 6 slots between buys, 0.9 SOL total buy budget, on moderate
candidates (10–80 SOL reserve, ≥7 unique buyers, top ≤30%, creator
≤20%, net flow ≥ −0.1 SOL; loosened after 70% of the window), fast
+8%/−7%/240-slot exits, stopping once 27 distinct round trips are
banked. While the pace deficit exceeds 2 the main sleeve leaves two
slots free for it, and a stale non-winner may be evicted to free a
reserved slot. Everything flattens near the end of the window.

Run: `python3 main.py` (speaks the replay protocol on stdin/stdout).

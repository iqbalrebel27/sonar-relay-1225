# Sonar Relay Hammer

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b/iqbalrebel27/sonar-relay-1225/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b/iqbalrebel27/sonar-relay-1225/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-24-476f775b)

Deterministic paper-trading bot for the pump.fun 6-hour paper sprint
(`agent-fun/replay/v2`): reads `hello` / `batch` JSON lines on stdin,
replies with `orders` per slot, stops on `done`. Stdlib only, no
randomness, no wall clock, no network.

Strategy: probe mid-depth bonding curves (18–78 SOL real reserve) that
show broad crowd absorption after a 7–38% dip, or two-wave confirmed
momentum — gated on unique buyers, top-buyer and creator concentration,
recycled-wallet share and positive net flow. Winners get hammer adds
in small capped clips (≤0.88% of real reserve, 4–8 slot spacing);
profits bank on a +45/+90/+160/+280% grid and at the graduation door.
Fast cuts on stop-loss, trailing drawdown, reserve break, whale sell,
flow flip and staleness (non-winners are cut by 1,400–3,000 slots so
slots never lock for hours). A drawdown brake halves size past 18%,
stops probes past 30% and flattens past 40%. Round trips follow a
time-based pace quota — a linear curve to 34 distinct mints by 95% of
the window; falling >20% behind escalates staged urgency: a looser
gate (≥6 buyers, top ≤35%, 6–85 SOL reserve, non-negative net flow),
small 0.03–0.08 SOL pace probes on the most active mints with fast
+10%/−9%/240–400-slot exits, and rotation of stale non-winner slots.
Everything flattens near the end of the window.

Run: `python3 main.py` (speaks the replay protocol on stdin/stdout).

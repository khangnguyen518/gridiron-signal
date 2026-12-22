# 0023. Ten thousand simulations, one game at a time

- Status: Accepted
- Date: 2026-12-22
- Extends: 0012

## Context
Live runs used 1,000 simulated games because the VM has 1 GB of memory and every NFL game was
simulated at once. Repeating one week (2026 week 16) with 40 different seeds showed the cost: the win
probability moved with a standard deviation of 1.0 points, and the change from one swap by 0.9. The
start/sit page called a swap clear at 1 point, and the "raise win probability" list acted at 0.2, so
both could report noise.

## Decision
- Simulate 10,000 games per week. NFL games are independent, so each is simulated on its own and only
  its players' points are kept.
- A swap must add at least 1 point of win probability to be suggested, in the Discord list
  (`MIN_SWAP_GAIN`) and on the page (`NOISE`).

## Results (2026 week 16, laptop)
| | 1,000, all games at once | 10,000, one game at a time |
|---|---|---|
| Win probability, standard deviation across seeds | 0.97 points | 0.31 points |
| Change from a swap, standard deviation (mean, worst) | 0.83, 0.95 points | 0.28, 0.37 points |
| Simulation time | 0.2 s | 1.7 s |
| Peak memory of the process | 346 MB | 340 MB |

The old way at 10,000 peaked at 1,525 MB. At 1,000 simulations the two ways give the same ranges: the
10th, 50th and 90th percentiles differ by 0.01 to 0.03 points on average.

## Consequences
- This removes sampling noise only. Errors in the projections and in the simulation's assumptions are
  larger, and more simulations do not reduce them.
- 20,000 would cut the noise by another 30% for twice the time, which those errors would hide.
- `nflm sim-backtest` keeps its own count. The distribution is unchanged, so nothing was retuned.

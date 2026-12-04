# Campus Analytics Gateway

COE 426 (Data Privacy) term project: private campaign measurement and supplier selection.

A retailer picks which of two ad campaigns to repeat, using:

1. **Private intersection-sum (PIS)** in MPC: matched-buyer count and capped spend per campaign, suppressed below 10 matches.
2. **Private supplier optimization** in MPC: least-cost feasible split of the order across 3 suppliers with private price, stock and shipping.
3. **Campaign selection**: score = capped spend - ad cost - landed cost; highest positive score wins, else `NO_RECOMMENDATION`.

Backend plan: Python (manifest, data prep, roles, CLI) + MP-SPDZ (semi-honest 3-party replicated secret sharing).

## Documents

- [Campus_Analytics_Gateway_SRS.pdf](Campus_Analytics_Gateway_SRS.pdf): requirements spec (v1.0)
- [term-project-guidelines.pdf](term-project-guidelines.pdf): course guidelines and rubric

## Status

Repository initialized. Implementation not started.

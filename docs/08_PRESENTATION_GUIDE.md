# 8. Presentation guide

The talk is **7 minutes plus 3 minutes of questions**. Grading (course guidelines) is 70%
technical (including innovation) and 30% communication. This page is a suggestion; adapt it.

## A suggested 7-minute plan

| Time | Speaker | Content | Source page |
|---|---|---|---|
| 0:00 to 1:00 | Member 1 | The problem: which campaign to repeat. Three owners who can't share data. The 7 roles and what each may see | 1 |
| 1:00 to 2:00 | Member 1 | The idea: 3 servers holding secret shares, two phases, the baseline example numbers (A: SAR 440 vs B: SAR 390) | 1, 2 |
| 2:00 to 3:15 | Member 2 | Phase 1: padding, all-pairs secret comparison, 10-buyer release rule, spend cap, secret handoff | 3, 4 |
| 3:15 to 4:30 | Member 3 | Phase 2: try every split obliviously, penalty for impossible splits, packed key, tournament, gated decision | 5 |
| 4:30 to 5:45 | Anyone | **Live demo** (script below) | 6 |
| 5:45 to 6:40 | Anyone | Evaluation: 8/8 correct, 4.8 s per run with malicious security (3.2 s semi-honest), 1,685x overhead, trade-offs (cap, suppression), the log leak we found and fixed | 7 |
| 6:40 to 7:00 | Anyone | Limitations and what we would do next | 1 |

## Demo script (about 75 seconds)

Start the demo **before** the talk and run the baseline once, so a result is ready even if
something is slow.

1. **Role: Decision owner. Run "SRS example".** "Procurement sees: repeat campaign A, order 40,
   25 from S1, 15 from S2, landed cost SAR 810. Point to the list on the right: it never sees
   supplier prices or which buyers matched."
2. **Switch to Supplier S2.** "S2 sees only its own award: 15 units. It doesn't see S1's award
   or anyone's price."
3. **Switch to Ad platform.** "The platform gave its data but gets back only COMPLETED."
4. **Switch to Retailer marketing, run "Campaign A has only 9 matched buyers".** "A is
   suppressed: no count, no revenue. Switch to Decision owner: B wins now."
5. **Click "SRS example" again.** "It returns immediately: a committed job is never computed
   again. This stops attacks that compare two nearly identical runs."

Backup if Docker fails: screenshots of these screens, and `evaluation/REPORT.md`.

## Innovation points to highlight

- **Malicious security at low cost.** We switched from semi-honest to malicious security
  with abort and, by testing MP-SPDZ's protocols and options, kept a full run under 5 s
  (the first malicious protocol we tried took 137 s for phase 1 alone).
- **Two MPC phases joined without revealing anything in between.** The spend of a suppressed
  campaign is used in the decision but never shown to anyone (secret handoff through
  shares saved in files).
- **The decision itself is private,** not only the inputs. The losing plan, the scores and
  the reason for "no recommendation" stay secret. Every output is gated.
- **Data-oblivious optimisation.** The supplier search tries all splits with fixed work, and
  uses a penalty cost, a packed key for the tie-break, and a halving tournament.
- **Run registry.** One result per job, refusal of relabelled or modified jobs, crash
  recovery. This addresses repeated-query attacks, which pure MPC doesn't.
- **The evaluation tests privacy, not only speed.** It checks bytes received, scans logs, and
  tests the 9/10 boundary. It found a real leak that we then fixed.

## Likely questions and short answers

**Q: Did you implement the cryptography yourselves?**
No. All the cryptography comes from MP-SPDZ 0.4.0, a widely used research MPC library. We
wrote the programs that describe what to compute, the input preparation, the clients, and the
system around it.

**Q: Why MPC and not homomorphic encryption?**
We have several data owners and need many comparisons (equality, less-than). Secret-sharing
MPC with 3 servers handles comparisons much faster than homomorphic encryption, and MP-SPDZ
supports external clients directly.

**Q: Why three servers?**
Replicated secret sharing with 3 parties and an honest majority is one of the fastest MPC
settings, and MP-SPDZ offers it with malicious security. Each server holds 2 of the 3 shares, so one server
alone learns nothing.

**Q: What if two servers collude?**
Then they can rebuild the secrets. Our security assumes at most one of the three is corrupt,
and that they are run by different organisations. In our demo they all run on one laptop, so
this separation is simulated.

**Q: What if a server cheats?**
It is detected. We use malicious security with abort (`sy-rep-ring-party.x`): every share
carries a MAC (a secret check value), so if a server changes a value, the honest servers
notice and the run stops without releasing any result. A cheater can make the run fail, but
can't get a false result accepted or learn secrets. It costs about 1.6 s more per run (4.76 s
vs 3.18 s for the semi-honest protocol) and about 11 times more data.

**Q: What is the difference between semi-honest and malicious security?**
Semi-honest assumes servers follow the protocol and only try to learn from what they see.
Malicious assumes they may do anything, including sending wrong values. Both still need an
honest majority: two colluding servers can rebuild the secrets.

**Q: Why compare all 64 x 128 pairs? Isn't that slow?**
It is the data-oblivious way: the work never depends on where the matches are. Sorting or
hashing would show the servers which entries matched. At our size it takes about 2.3 s.

**Q: Why pad to 64 and 128 rows?**
So the number of values sent doesn't reveal how many people saw the ad or bought.

**Q: What if a campaign has more than 64 people? Why not send several buckets of 64?**
Today the run is refused before computing. Sending as many buckets as needed would leak a
range (3 buckets means 129 to 192 people). The number and size of what is sent must depend
only on a public maximum, so a real system would agree on a bigger fixed maximum and use a
hashing-based PSI protocol for speed. See page 4.

**Q: Why the threshold of 10 buyers?**
A tiny count, like 1 or 2 buyers, could identify individuals. The rule is applied inside MPC,
so even the servers don't learn whether a campaign was suppressed.

**Q: Why cap spend at SAR 1,000?**
So one big spender can't dominate the result or be spotted through it. Cost: A's revenue
drops from SAR 1,550 to SAR 1,450 in the baseline.

**Q: Is this PSI?**
It's a PSI variant called **private intersection-sum**: instead of revealing which tokens are
in both lists, it reveals only the size of the intersection and the sum of the buyers' spend.

**Q: Can a supplier learn something about competitors?**
Only from its own allowed output. For example, if it got 0 units it knows others were cheaper
or had enough stock. MPC protects inputs, not what the allowed results imply. We list this
as output leakage in the evaluation.

**Q: Why try all splits instead of a smart algorithm (greedy, linear programming)?**
A smart algorithm takes different steps depending on prices and stock, which would leak them.
Trying all splits has fixed work. For 100 units that's 5,151 splits per campaign and about 21
MB of traffic, which is still fast.

**Q: How do you know the MPC result is correct?**
We compare every output with a plain Python calculator (`reference.py`). For the optimisation,
a plain copy of the MPC algorithm (`select_sim.py`) is also tested against 400 random cases.
The real MPC passes 8 of 8 evaluation scenarios and 11 end-to-end test scenarios.

**Q: Why is it 1,685 times slower than plain Python?**
Every multiplication and comparison needs messages between servers. 2.9 ms becomes about
4.8 s, which is still far below the SRS limit of 120 s.

**Q: Why doesn't time grow with order size in your scaling test?**
All servers are on one laptop, so sending data is nearly free and start-up costs dominate.
Data does grow (3.5 MB to 21.1 MB). On a real network, time would grow with it.

**Q: What stops someone from running the job twice with a small change, to learn about one buyer?**
The run registry. A job runs once. The same settings under a new name are refused
(`RELABELED_SCOPE`), and changed settings under the same name are refused (`MODIFIED_SCOPE`).

**Q: Is the web page secure?**
No, it's a demo. The role switcher isn't a login. A real deployment would need sign-in per
role and the three servers in three separate organisations.

**Q: What would you do next?**
Run the three servers on separate machines or clouds (we already use malicious security);
add real authentication; possibly add differential privacy noise to the released counts.

## Numbers to remember

| Fact | Value |
|---|---|
| Baseline scores | A: SAR 440, B: SAR 390, A wins |
| Baseline plan | 40 units: S1 25, S2 15, S3 0, landed cost SAR 810 |
| Matched buyers | A 18 (SAR 1,450), B 23 (SAR 1,850) |
| Secret equality tests in phase 1 | 16,384 (64 x 128 x 2) |
| Splits | 861 for A (40 units), 1,891 for B (60 units), max 5,151 |
| Security | Malicious with abort (`sy-rep-ring-party.x`), honest majority |
| Full run | 4.76 s median, 6.73 s first run (semi-honest: 3.18 s) |
| Overhead vs plain | about 1,685x |
| Traffic | 30.2 MB phase 1, 9.5 MB phase 2 (semi-honest: 2.8 and 0.8 MB) |
| Correctness | 8 of 8 evaluation scenarios, 47 unit tests, 11 MPC test scenarios |

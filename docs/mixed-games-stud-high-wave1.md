# Stud High synthetic street controls

`tests/test_stud_high_wave1.py` uses invented PHH hands and an isolated SQLite
database. The expected cards, actions and outcomes are specified in the test.

| Case | Expected | Observed | Exclusion or control |
| --- | --- | --- | --- |
| S13 paired door | p1 Kc/Kd may open 5 or 10 | Both accepted | PHH Stud High rules |
| S13 other seat pairs | p1 Kc/Qd, p2 9c/9d | Pair belongs to p2; separate showdown controls verify stored third/fourth cards for each seat | p1 cannot inherit p2's pair |
| S13 later pair | Kc/Qd/Kd | Fourth 10 rejected, fifth Kd visible | Fifth does not establish fourth sizing |
| S13 checks | p1 checks, p2 checks or opens 5 | No p1 opening bet | Facing p2 is a separate decision |
| S13 sizing | Fourth 10 followed by raise to 20 | Accepted; raise to 20 after 5 rejected | Short opening all-in of 3 retained separately |
| S14 fifth | p1 checks, p2 bets 10, p1 folds/calls/raises | Each first response retained; closing call follows reraise | Sixth and seventh decisions have separate streets |
| S10/S12 raised seventh | One winning p1 caller | 1/1 with private or explicitly shared seventh | Sixth p2 call excluded |
| S10 short call | One losing p2 caller, 5 paid, 5 returned to p1 | 0/1, all-in flag and return verified | No monetary efficiency inferred |
| S10 split | p1 receives a positive share | 1/1 | Split is a positive showdown share |
| S11 early all-in | p3 all-in on third, p2 calls seventh | Only p2 0/1 | Early all-in runout has no call |
| S11 sixth only | p2 calls sixth, seventh checks through | No final-call rows | Dealing seventh alone is insufficient |
| Five-card / Hold'em controls | No Stud metric | No rows | Five-card is a catalog gate control; Hold'em is a synthetic imported hand |

The focused suite passes 21 cases. The PHH importer provides the fixed Stud
High sizing convention exercised here. It does not establish room-specific
double-bet rights or a one-size-only Stud High profile. The requested #1503
contextual rates and their HUD/report aggregation remain unimplemented. These
tests establish the underlying observations and existing #1497 metric only.
No live histories, external databases or additional database backends were used.

## Settlement code review notes

The Codacy summary for PR #1639 reported security, complexity, best-practice
and unused-code findings. Runtime validation uses explicit branches, and the
settlement helpers have typed arguments. The unused importer fixture arguments
were removed from the Stud tests. The result and input dataclasses retain their
fields because each records a distinct part of the evidence or diagnostic.
The classification branches distinguish separate settlement outcomes and the
ledger checks preserve their ordering. The public summary does not identify
individual remaining findings, so the latest Codacy result requires a new scan.

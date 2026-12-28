# Weighted equity for replay decisions

The read-only calculation in `replay_weighted_equity.py` accepts a
`ReplayContext`, Hero's known cards and an explicit list of weighted concrete
opponent pockets. It uses the existing equity engine and its range validation.
It never reads the opponent's recorded pocket or a later board.

The caller supplies the effective call price and the eligible pot in cents.
The call price is checked against the pre-action decision and Hero's stack.
The caller must establish that one eligible pot exists. Unverified economics,
multiway decisions, tournaments and other games are refused. Rake can be
unknown. In that case the result contains equity without call EV or a
rake-adjusted threshold.

For a closing decision, incremental call EV in big blinds is
`(equity × (eligible pot + call − rake) − call) / big blind`. Earlier streets
with betting left show equity only. An all-in can close betting before the
river. The result retains normalized legal weights, blocked combination count,
model revision and engine sample information.

`AsyncReplayRange` uses the existing equity worker. Invalidate its generation
on a seek or range edit and close it with the dialog. A UI must check the
generation again on the main thread after dispatching a result. The worker's
persistence callback performs no writes.

The Replayer controls and frame-to-request adapter remain to be integrated
under #1689. The existing showdown view stays unchanged.

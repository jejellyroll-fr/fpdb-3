# Everleaf native regression fingerprints

The four updated fingerprints were compared hand by hand with the baseline.
The source-ledger tests in `test_everleaf_game_recognition.py`,
`test_everleaf_stud_streets_1577.py` and
`test_everleaf_stud_action_order_1577.py` independently check the labels,
street markers and action order.

| Fixture | Hands | Only changed field | Source evidence |
|---|---:|---|---|
| FLO8 March 2010 | 74 | gametype | Explicit Omaha Hi/Lo header |
| PLO8 March 2010 | 23 | gametype | Explicit Omaha Hi/Lo header |
| Stud August 2011 | 6 | actions | Explicit fourth through seventh street markers |
| Stud July 2011 | 5 of 19 | actions | Completion remains in source order |

No player, card, award, board or pot fields changed in these fingerprints.
The August format and July action-order tests use the native lines as their
oracle. Native Razz remains unverified. These fingerprints supplement those
tests and do not establish native correctness by themselves.

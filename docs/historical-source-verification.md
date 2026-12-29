# Historical source verification

`compare_saved_nlhe_source` compares a supplied parsed NLHE hand against a
stable database snapshot. It checks the site-scoped hand identity, game and
blind level, player identities, seats, starting stacks, and ordered action
numbers, actors, types, amounts and all-in flags. It performs SELECTs only.
A mismatch returns a reason and, for action differences, the action number.
Diagnostics omit player names and history text.

A match establishes agreement with the supplied source. The caller must
independently establish that the original history is authentic and complete.
A matching truncated history is not proof of completeness. The caller must
also provide a consistent database snapshot. Unsupported games and unverified
seats are rejected.

The SQLite test imports the 78-hand repository fixture into a disposable
database and checks every hand. Mutations of an action, stack, blind level,
missing action and NULL all-in flag must fail comparison. No repair is
performed. Server backend certification and integration with the repair
coordinator remain outstanding.

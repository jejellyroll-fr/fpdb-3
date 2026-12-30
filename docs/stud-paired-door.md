# Stud High paired doors

`stud_paired_door.paired_door_observations` projects canonical decision
contexts and action rows for fourth street. It checks the actor and action
identity before using the public third and fourth cards. A paired door on
another seat or a pair first exposed later does not qualify as the actor's
paired door.

The opening rate and the full-size choice rate have separate denominators.
Supply `double_allowed` from the applicable room and format policy, keyed by
the context's `decision_key`. An absent policy leaves size rights unknown.
The opening opportunity still uses the canonical betting rights. A stack
unable to fund the big bet cannot enter the full-size choice population.
`summarize_paired_door` reports check, small and big choices on the same
eligible population and keeps unknown and excluded decisions separate.

This projection covers fourth street only. Fifth-street commitment,
later exposed pairs, seventh-street breakdowns and display integration remain
separate work. Razz and Stud8 are excluded.

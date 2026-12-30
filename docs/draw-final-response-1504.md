# Call then Pat final response

The Draw Research transition ledger records the bettor's last observed
betting action on the final round, with its source action number. The
breakdown separates this action alongside the caller's prior draw count and
the bettor's final draw count. The streamed and in-memory reports use the same
dimensions.

The action remains unknown when the bettor's final draw or subsequent betting
action is missing. A corrupt persisted action invalidates the dependent
transition during reconciliation. This is a retrospective observation and
does not establish a player's intent.

`test_call_then_pat_retains_bettors_last_observed_final_action` covers a
synthetic two-player sequence with a final call at action 9. Removing the
bettor's draw or the final action leaves the final response unknown. The
existing transition dependency and streaming suites check reconciliation and
report parity.

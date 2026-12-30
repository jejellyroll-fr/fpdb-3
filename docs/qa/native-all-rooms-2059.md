# All rooms native reporting

Select **All rooms** in a report's Hero selector to use the last selected
hero profile. The default profile is used until a profile is selected. If no
profile exists, configured room aliases are used. Select a room or profile
again to return to the previous single-room or profile workflow. Site
checkboxes continue to restrict the resolved players.

In Ring Player Stats and Tournament Player Stats, **Native totals** opens a
read-only breakdown for the sidebar selections. It keeps currencies separate
and labels SwC values by their stored unit. Cash BB/100 uses each hand's own
blind and excludes hands with unknown or nonpositive blinds. Tournament
results sum materialized entries and count each tournament once per player.
Unknown results are counted separately. Ring Player Stats also applies the
hand and starting-card filters from its detail dialog.

The native tournament calculation uses the integrated #2053 behavior.
Historical conversion remains a separate stage requiring dated unit rules
from #2054. No rates are fetched and no stored amounts are modified.

Run the disposable SQLite and off-screen dialog checks with

```sh
QT_QPA_PLATFORM=offscreen python -m pytest -q tests/test_all_rooms_2059.py
```

The independent synthetic ledger also runs on SQLite with
`python -m pytest -q tests/test_native_room_sql_2059.py`. PostgreSQL and
MySQL require `FPDB_2059_SQL_CERT=1` and the disposable loopback settings
documented in `tests/helpers/native_wave2_sql.py`. The test refuses databases
containing any tables. It checks repeated imports, two cash stakes, weighted
BB/100 and a tournament with two paid re-entries.

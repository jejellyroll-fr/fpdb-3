# All rooms native reporting

Select **All rooms** in a report's Hero selector to use the last selected
hero profile. The default profile is used until a profile is selected. If no
profile exists, configured room aliases are used. Select a room or profile
again to return to the previous single-room or profile workflow. Site
checkboxes continue to restrict the resolved players.

In Ring Player Stats, **Native totals** opens a read-only breakdown for the
sidebar's date, stake, game, currency and seat selections. It keeps currencies
separate and labels SwC values by their stored unit. BB/100 uses each hand's
own blind and excludes hands with unknown or nonpositive blinds. Unknown
profit rows are counted separately. The breakdown does not include additional
hand-level filters applied in the report's detail dialog.

This first stage covers cash reporting. Tournament totals and historical
conversion require the integrated #2053 evidence and dated unit rules from
#2054. No rates are fetched and no stored amounts are modified.

Run the disposable SQLite and off-screen dialog checks with

```sh
QT_QPA_PLATFORM=offscreen python -m pytest -q tests/test_all_rooms_2059.py
```

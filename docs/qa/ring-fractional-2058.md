# Ring Player Stats fractional stakes

The summary displays stored hundredths for both blind bounds and the ante.
Whole-number blind values retain their compact display, while a positive ante
is displayed with two decimal places. Unknown bounds remain unknown. Currency
and fast-table labels are unchanged.

The change affects display only. It does not change SQL, stored amounts,
translations or currency conversion.

Run the independent cases and the disposable SQLite filtered-model check with

```sh
python -m pytest -q tests/test_ring_fractional_2058.py tests/test_ring_stats_controller.py
```

The model check refreshes different stake selections and grouping modes and
compares stored hand and player-profit rows before and after rendering.

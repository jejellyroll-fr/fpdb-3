# Reading a guide

A fixture page, not a user guide: it holds one of every construct the reader has
to render (#1127), so a test can point at it instead of at a guide whose wording
is free to change. Accents (Cap-Haïtien, ñ, ü), a currency (€), a card suit (♠)
and Japanese (日本語) check that nothing is mangled on the way in.

## A table

| Filter | Applied | Meaning |
| --- | --- | --- |
| **Games** | All | No restriction. |
| **Stakes** | 2 selected | Exactly `NL2` and `NL5`. |

## A list

- The first line of a list.
- The second, with **bold**, *italic* and `inline code`.
- A third, long enough to wrap when the window is narrow: the reader keeps the
  bullet with its text rather than dropping it to the left margin.

## Fenced code

```sql
SELECT count(*) FROM hands WHERE gametype = 'holdem';
```

## An inline image

![Two halves, split down the middle](images/marker.png)

## The last section

[Back to the table](#a-table) scrolls without reloading anything, and this
paragraph sits far enough down the page that a jump to it is measurable: the
vertical scroll position has to move for the anchor to have been followed.

## A reference this build cannot follow

[the published guide](https://example.com/fpdb-3/docs/filters.md) is an external
reference, and [a sibling page](sibling.md) is one the reader does not follow
yet (#1130).

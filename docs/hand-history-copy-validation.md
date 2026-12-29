# Hand-history copy validation

The fixture CLI compares parser-visible hands after applying its declared name
and table transformations. The comparison includes ordered actions, cards,
seats, stack commitments, returns, pot eligibility, individual collections,
rake and totals. A mismatch prevents output.

The contributor batch validator additionally compares explicit English
PokerStars award lines, uncalled returns and hand summaries. It requires
complete parses and matching seat observations in file order. Differences
contain only file and hand ordinals and field names.

The native adapter currently supports single-board, non-split hands with
explicit collection lines. Split-pot awards, multiple boards, summary-only
files and unsupported settlement formats remain unverified. A contributor
export must stay disabled when any required evidence is unavailable. The
adapter does not certify external tournament summary associations.

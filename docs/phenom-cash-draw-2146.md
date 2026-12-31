# Phenom cash draw variants · #2146

Synthetic regressions cover Badugi fixed limit, Badeucy fixed limit and
2-7 Single Draw no limit. The parser keeps four-card Badugi hands separate
from five-card variants and rejects extra Single Draw markers. Tournament
headers remain unsupported. A replacement deal and its discard count produce
one exchange.

SQLite tests cover import, duplicate detection and reload. The existing
fixed-limit Triple Draw and Stud tests remain in the regression run.
The 21 native candidates have not been independently certified here.
An unreconciled payout and rake remains a partial hand, including the reported
one-cent Badeucy discrepancy. No amount is adjusted to make it balance.

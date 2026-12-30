# Research action index pilot

Draw Research builds one index from the canonical normalized, eligible rows for
each hand. The index retains source rows, separates streets, and resolves a
cutoff using the hand, actor, street, street index and global action number.
Unknown or conflicting identities make subsequent cutoffs unavailable. Prefix
views share storage and exclude the current action. The index has no database
access or global cache and is released with the hand.

The pilot uses the existing situation producer and betting eligibility rules.
Other Research families remain on their existing paths. The index exposes
both hand and street prefixes for subsequent adoption.

Run the synthetic allocation comparison with
`python -m tools.benchmark_research_action_index`. On macOS ARM64 with Python
3.13.13, one run with tracemalloc reported the following peaks and CPU times.
The comparison retains all prefixes, as the Draw decision report does.

| Actions | Legacy peak | Indexed peak | Legacy CPU | Indexed CPU |
| --- | ---: | ---: | ---: | ---: |
| 30 | 10,856 B | 31,264 B | 0.000041 s | 0.000172 s |
| 1,500 | 9,245,548 B | 1,022,136 B | 0.004272 s | 0.007259 s |

The index has overhead for short histories and the measured CPU time was higher
in both cases. Long retained histories used less peak memory. These timings
are a microbenchmark and do not establish end-to-end throughput.

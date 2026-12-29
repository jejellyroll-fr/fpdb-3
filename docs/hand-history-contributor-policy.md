# Contributor privacy policy

The contributor policy currently describes English PokerStars tournament
transcripts. Other rooms and formats are rejected. The existing fixture CLI
retains its own defaults and ID-preservation behavior.

| Category | Treatment | Reason |
| --- | --- | --- |
| Names and Hero | Required | Participant and account identities |
| Hand, tournament and table IDs | Required | Links to original records |
| Metadata and chat | Required | Requester, account tokens, personal paths and free text |
| Dates and times | Configurable | One consistent shift preserves intervals. Unshifted times identify events |
| Cards and action order | Retained | Needed for analysis. Distinctive play can identify a hand |
| Stakes and prizes | Retained | Needed for analysis. Values can identify an event |

The same policy validation must be used for UI choices, restored settings and
worker requests. Select all may change only configurable choices. A time
choice requires an explicit shift. Unsupported choices fail validation.

The preview writer records replacement categories and output-relative Qt
UTF-16 spans. It records removed lines separately without retaining their
contents. Its normalized text is for local display only. Counts may be used
in status messages. Preview text and reverse mappings must remain private.

This policy describes permitted transformations. Publication still requires
the batch worker to apply them and the independent validator to verify the
complete output.

## Desktop and worker behavior

The desktop offers an automatic batch-wide time shift or an explicit number of
weeks earlier. A contributor export always shifts times. Developer fixtures
retain their original timestamps and identifiers, and the desktop disables
the shift control in that mode. The service rejects unsupported shift requests
and unknown worker options.

The local preview highlights replacements by category using UTF-16 offsets
compatible with Qt, including across page boundaries. Removed chat lines are
reported separately as counts. These annotations stay in the private preview
channel and are excluded from the shareable report and exported files.

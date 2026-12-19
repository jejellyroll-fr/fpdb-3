# Forum-ready copy for a public replay spot (#1119)

A replay spot shared on a forum needs more than a rendering: it needs text a
stranger can paste into a post, with an optional public link, an explanation of
how to attach the image when the destination does not host HTML, and no local
path, private identifier, automatic upload or unusable image link anywhere in
it.

`fpdb_3_legacy/replay_forum.py` produces that copy. Parent epic #1108; it
extends the #400 renderers (`hand_share`) through the #1113 prefix
(`replay_prefix.prefix_view`) and the #1111 allowlist (`replay_share`). The
dialog wiring (#1118) and the PNG export (#1117) are separate issues that
consume it.

## One view, three formats

`forum_copy(view, options)` takes the `PublicHandView` the visual preview
shows and returns a `ForumCopy` with three bodies built from that same view:

| Body | For |
| --- | --- |
| `bbcode` | classic forums: `[b]`, `[i]`, `[url]`, `[img]` |
| `markdown` | GitHub, Discord and modern forums: bold, lists, links, images |
| `text` | the plain-text fallback for anything that renders no markup |

`ForumCopy.for_format(name)` picks a body and **falls back to plain text** for
anything a destination does not render. `spot_forum_copy(hand, cutoff,
options)` is the end-to-end path: `prefix_view()` (#1113) then `forum_copy()`.

The hand body inside every format is `render_export()` of that same view, so
**amounts, seat aliases and truncation match the visual preview by
construction** -- the tests assert the preview's seat lines and action lines
appear verbatim, and that nothing after the cutoff street appears.

## User-supplied parts, validated and escaped

`ForumOptions` carries three optional user inputs. All are validated
(`ForumRefused`, every reason listed) and escaped per format with #400's
escapes:

| Input | Rule |
| --- | --- |
| `note` | free text, escaped per format (bbcode brackets become entities, markdown metacharacters are backslash-escaped); control characters are refused |
| `link` | an absolute `http(s)` URL with a public host and a valid port (0-65535): no local paths, no `file:`/`ftp:`/`javascript:`, no scheme-less strings, no whitespace or markup breakers, no credentials, no loopback/private/link-local hosts **in any spelling** (dotted quad, abbreviated `127.1`, integer `2130706433`, hex `0x7f.1`, octal `0177.0.0.1`, trailing-dot names) |
| `image` | the same URL rules; without one, **no image tag is emitted** and the copy instead explains how to attach the exported PNG manually |

The module performs **no network I/O**: nothing is ever uploaded, and a raw
hand, history or database object never reaches it (a `PublicHandView` is
required, so private identifiers cannot ride along).

## Example 1 -- a Stud8 question (bbcode)

A stud hi-lo hand cut at the first sixth-street decision (#1113), with a note
and a public link -- real output of `spot_forum_copy`:

```text
Stud8, sixth street: Hero is up against two opponents. What would you do here?

[url=https://forum.example/t/stud8-sixth]https://forum.example/t/stud8-sixth[/url]

[b]FL 7 Card Stud Hi/Lo - $0.04/$0.08[/b]

Villain 1: $1.46
Villain 2: $0.93
Hero: $1.60
Villain 3: $1.16

Blinds and antes
Villain 1 posts ante $0.01
Villain 2 posts ante $0.01
Hero posts ante $0.01
Villain 3 posts ante $0.01

3rd street - Pot $0.04
Villain 1 [Kc]
Villain 2 [7c]
Hero [5d Ks 2h]
Villain 3 [3d]
Hero brings in for $0.02
Villain 3 calls $0.02
Villain 1 calls $0.02
Villain 2 calls $0.02

4th street - Pot $0.12
Villain 1 [4d]
Villain 2 [Qh]
Hero [9h]
Villain 3 [7s]
Villain 1 checks
Villain 2 checks
Hero checks
Villain 3 checks

5th street - Pot $0.12
Villain 1 [Qd]
Villain 2 [9s]
Hero [Js]
Villain 3 [Jh]
Villain 1 checks
Villain 2 checks
Hero checks
Villain 3 checks

6th street - Pot $0.12
Villain 1 [5s]
Villain 2 [6s]
Hero [4c]
Villain 3 [5c]

[i]Attach the exported PNG to this post; this forum does not host HTML.[/i]
```

The 6th street opens as a phase marker with its up cards and no action yet --
the exercise ends exactly before the decision -- and no 7th street appears.

## Example 2 -- a completed hand (markdown)

The same module over a completed hand's full view (`build_export_view`,
results kept), abridged -- real output of `forum_copy`:

```markdown
A completed 4-way split pot - how would you have played the river?

**NL Hold'em 9-max - $0.25/$0.50**

- Villain 1: UTG - $58.50
- …
- Hero: SB - $38.55
- Villain 8: BB - $50.00

**Blinds and antes**
- Hero posts SB $0.25
- Villain 8 posts BB $0.50

**Preflop - Pot $0.75**
- Hero [Jc 3s]
- …

**River [2d Ks Ad Kd] [2h] - Pot $2.00**
- Hero checks
- Villain 8 checks
- Villain 2 checks
- Villain 7 checks

**Summary**
- Villain 2 shows [6s 5c]
- Villain 7 shows [9h 5h]
- Villain 8 shows [Th 9d]
- Villain 2 wins $0.45
- Villain 7 wins $0.45
- Hero wins $0.50
- Villain 8 wins $0.50
```

## Verified support vs untested integrations

**Verified** (by `tests/test_replay_forum.py`, 30 tests, and by inspection of
the emitted subset):

- the bbcode subset emitted -- `[b]`, `[i]`, `[url]`, `[img]` -- and the
  entity escaping that keeps user text from opening a tag;
- the markdown subset emitted -- bold, lists, `[label](<url>)` links,
  `![alt](<url>)` images -- and the backslash escaping of user text;
- URL validation: local paths, non-web schemes, credentials, invalid ports,
  loopback and private hosts in every browser-accepted spelling, and markup
  breakers are all refused;
- the plain-text fallback for destinations that render no markup;
- that no private identifier from the source hand reaches any output.

**Untested** (honest limits):

- no live forum platform (phpBB, vBulletin, XenForo, Discord, GitHub, Reddit
  …) has been posted to -- the module performs no network I/O, so how each
  platform renders the emitted subset is unverified beyond the format rules
  above;
- the PNG itself comes from #1117, which is a separate issue: the attach note
  describes the manual flow, and no image is produced here;
- the share dialog wiring is #1118, also separate: this module is the
  copy-generation half it will call.

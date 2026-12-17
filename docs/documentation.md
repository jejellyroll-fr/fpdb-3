# Writing the documentation

Where a page belongs, how its references are written, and the command that keeps
them reachable ([#1129](https://github.com/jejellyroll-fr/fpdb-3/issues/1129),
parent [#1126](https://github.com/jejellyroll-fr/fpdb-3/issues/1126)).

## Where a page goes

| place | what belongs there |
| --- | --- |
| `docs/` | one page per subject, named after the subject, not after the issue: `query-engine.md`, `replay-point-in-time.md` |
| `docs/BACKLOG.md`, `TECHNICAL_DEBT.md` | the deferred work, generated or curated; not a place for a new feature's manual |
| `README.md` | what the program is and how to start it; the entry point for a newcomer, kept short |
| `PARSER_SUPPORT.md` | the room-by-room support table, one row per site |
| a module docstring | what a file guarantees and why; the page links to it rather than repeating it |

A page that documents a contract states it once. When two pages describe the same
rule, one of them is a link: the reader cannot tell which of two versions is right.

## How a reference is written

- **Relative, from the file it is written in.** `[the cutoff](query-engine.md#the-cutoff-what-before-means)`
  in `docs/` is `[the cutoff](docs/query-engine.md#...)` in a page at the root. An
  absolute path (`/docs/x.md`) and a `file:` URL are refused: neither means anything
  inside a bundle or on another machine.
- **Anchors come from headings**, not from an index nobody maintains. The rule is the
  one a Markdown reader applies: lowercase, punctuation dropped, spaces to hyphens,
  accents and `_` kept, a repeated heading numbered `-1`, `-2`. So `## The cutoff: what
  "before" means` is `#the-cutoff-what-before-means` and `## Une section accentuée`
  is `#une-section-accentuée`.
- **Images are references too.** A missing PNG renders as alt text and nobody notices
  in review.
- **Remote references are allowed and never checked.** They are accepted as written;
  no build fetches them. Use one for a source you cannot host, and say what it is.

## The check

```bash
python tools/check_docs_links.py            # the whole repository, reporting only
python tools/check_docs_links.py --check    # the same, exit 1 when a reference is broken
python tools/check_docs_links.py docs/ README.md --check   # a subset
python tools/check_docs_links.py --remotes  # also list the remote references, never fetched
python tools/check_docs_links.py --strict   # also report links to an existing directory
```

It runs offline, without Qt and without Node, so the `quality` job runs it next to the
translation and debt checks. What it reports, with the file and line it was written on:

| reference | verdict |
| --- | --- |
| a relative path that does not exist | broken |
| an anchor no heading of the target produces | broken |
| a same-page anchor no heading produces | broken |
| an image that is not there | broken |
| a path that resolves outside the repository, directly or through a symlink | broken |
| an absolute filesystem path | broken |
| a scheme other than `http`, `https`, `mailto` | broken |
| a remote page or image | accepted, never fetched |
| an existing directory | accepted; `--strict` reports it, because an offline bundle has no listing to open |

Anchors are asked of Markdown files only: `picture.png#chunk` is a mistake, not a
fragment of an image.

## Adding a case

The checker's own corpus is `tests/fixtures/docs_links/`. It holds an honest page
(`guide.md`, `sibling.md`, `sub/child.md`) and a deliberately broken one (`broken.md`),
and `tests/test_check_docs_links.py` asserts both the single rules and the exact list of
targets `broken.md` must produce — so a rule that stops firing is a failing test rather
than a quiet gap. That directory is skipped by the whole-repository scan for the same
reason it exists.

A new rule says what it refuses in one line of the module docstring, gets a case in
`broken.md`, and a test that names it.

# Adding a string the user can see

The rule for a new user-visible string, and the gate that holds it
([#1172](https://github.com/jejellyroll-fr/fpdb-3/issues/1172)). Read this
before adding a label, a tooltip, a menu entry or a dialog message.

## 1. Mark the string in the source

Wrap it in `_()` for a string read at run time, or `N_()` for a string stored
and translated later (a preset name, a column title, a list of options):

```python
self.setToolTip(_("Show the filter sidebar"))
NAME = N_("Half Pot Limit")
```

Keep the English source short and self-contained, and do not build a sentence
out of pieces: a translator cannot reorder fragments, and `"%s " + _("entries")`
is untranslatable word order. Use one string with a placeholder instead.

## 2. Refresh the template and merge the catalogues

```bash
python tools/update_pot.py            # rewrite locale/fpdb.pot
python tools/update_pot.py --merge    # merge every locale/fpdb-*.po against it
python tools/update_pot.py --check    # fail if either is stale
```

`--merge` runs `msgmerge`, which **guesses** a translation for a new msgid from
a similar existing one and marks it `#, fuzzy`. The guess is usually wrong
("Knockouts this month" was answered "Knockouts uniquement"), and a fuzzy entry
is hidden from every completion count. Read each new entry and replace the
guess by hand.

## 3. Write the French by hand

French is the one catalogue this repository writes itself; the other thirteen
languages are community-maintained and fall back to English, which is correct
for them. For `locale/fpdb-fr_FR.po`:

- **Never leave `msgstr ""` empty.** An empty translation falls back to the
  English source on a French screen, and `msgfmt -c` accepts it, so nothing
  fails. `tests/test_french_catalogue.py` fails on it.
- **Read the string in its source module before translating it.** The English
  alone can mislead: a tooltip, a column header and a log line with the same
  words are three different things.
- **A translation handed over as several quoted lines is concatenated
  literally.** Every line but the last must keep its trailing space, or two
  words fuse ("Écrans " + "cashuniquement."). msgmerge then re-wraps the entry
  and the join hides inside a line, so check the *parsed* value, not the file:

  ```bash
  python -c "from pathlib import Path; from fpdb_3_legacy import i18n_compile; \
  print(i18n_compile.parse_po(Path('locale/fpdb-fr_FR.po'))['Per page:'])"
  ```

- **One string, one translation.** A msgstr that carries its own sentence plus
  another string's translation shows both fused on screen. If you find one,
  give each entry only its own sentence.
- **Drop the `#, fuzzy` flag** once you have written the translation; leaving
  it on hides the string from the completion count. Edit entry by entry: the
  file's 118 `#, fuzzy` lines all sit on obsolete `#~` entries, and a line-wise
  filter across the file once erased all of them.
- **French typography**: a space before `:` `;` `!` `?` and after `.` `,`
  between two sentences. The gate fails on a capital letter straight after a
  period, and on a word fused to the next one.

## 4. Run the gate

```bash
python -m pytest tests/test_french_catalogue.py tests/test_translations.py
msgfmt -c -o /tmp/fpdb-fr.mo locale/fpdb-fr_FR.po
python tools/update_pot.py --check
```

`tests/test_french_catalogue.py` walks the active entries of the French
catalogue and fails on four things:

| check | what it catches |
| --- | --- |
| `test_no_active_entry_is_left_untranslated` | an empty `msgstr` |
| `test_no_active_entry_is_marked_fuzzy` | `#, fuzzy` on an entry msgfmt would use |
| `test_no_translation_fuses_two_words` | a word fused to the next one at a line wrap |
| `test_no_translation_runs_two_sentences_together` | a capital straight after a period, comma or colon |
| `test_the_french_wording_of_the_strings_this_change_owns_is_pinned` | a wording that drifts from the pinned text |

Two limits, stated rather than pretended away:

- **A general "is this French sentence well formed" check is not automatable.**
  Fusing two *lowercase* words ("cashuniquement") leaves no trace a program can
  see without a dictionary; only the pinned wording catches it, and only for
  the strings that are pinned. The gate's word-fusion check sees a fusion that
  produces a mixed-case token, and its punctuation check sees a missing space
  after a period, a comma or a colon.
- **A translation that copies its msgid verbatim cannot be told from a correct
  one.** "No Limit" and "Standard" are the same word in French, so the gate does
  not try.

Exemptions are by name, in the test file (`UNTRANSLATED_EXEMPT`,
`FUZZY_EXEMPT`, `FUSED_WORD_EXEMPT`), each with a comment saying why. A legacy
parser log line that is written for a log file rather than a screen belongs on
`UNTRANSLATED_EXEMPT`; do not leave it empty and do not translate it into
something a user will never read.

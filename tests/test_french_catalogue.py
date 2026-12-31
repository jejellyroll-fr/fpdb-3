"""The French catalogue is held to what a French screen must show (#1172).

Three defects of one family were live in ``locale/fpdb-fr_FR.po`` and no gate
reported any of them.

* **41 msgids carried an empty ``msgstr``.** On a French screen they read as
  English. ``msgfmt -c`` accepts an empty translation -- falling back to the
  source is correct for the thirteen other languages -- so nothing failed, and
  ``tools/update_pot.py --check`` only prints the completion percentage.
* **Three translations carried two wordings run together**: their own sentence
  plus the whole translation of another string. The issue knew of one
  ("The review data could not be read." also carried the PokerTracker 4
  message); a scan for a capital letter straight after a lowercase one found
  the other two ("…enregistréImpossible d'enregistrer…", "…ouvertTaguer les
  mains…"). A translation handed over as several quoted lines is concatenated
  *literally*, so a line that ends without its space fuses two words, and
  msgmerge then re-wraps the entry so the join hides inside a line: no scan of
  the file's shape can see it, only the parsed value can.
* **`msgmerge` marks the translation it guesses for a new msgid ``#, fuzzy``**,
  which hides it from every completion count until a translator reads and
  replaces it by hand.

The gate below walks the *active* entries of the French catalogue -- obsolete
``#~`` entries are what msgfmt ignores, and the 118 ``#, fuzzy`` lines of this
file all sit on those -- and fails on five things:

1. an active entry with an empty ``msgstr`` (#1172 item 1);
2. an active entry carrying ``#, fuzzy`` (#1172 item 3);
3. a word fused to the next one in the parsed value;
4. a sentence run into the next one, without the space French writes;
5. a wording that drifts from the text this catalogue is supposed to say, pinned
   word for word as #1177 pins the twelve preset strings.

Items 3 and 4 are the class #1177 fixed for the preset descriptions, generalised
here from twelve pinned strings to every entry of the catalogue.

What is deliberately **not** automated: whether a French sentence is well
formed, and whether a translation says what the English source means. Both need
a reader; a test can only compare the parsed value with a text a human wrote
down, which is what the pin in ``FRENCH_PINNED`` is. Equally not automated:
spotting a translation that is a verbatim copy of its msgid -- "No Limit" and
"Standard" are correctly identical in French, so the machine cannot tell that
from an untranslated string.

The rule for adding a new string, step by step, is docs/translating-a-string.md.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

from fpdb_3_legacy import i18n_compile

REPO_ROOT = Path(__file__).resolve().parent.parent
FRENCH = REPO_ROOT / "locale" / "fpdb-fr_FR.po"

#: Msgids that may stay untranslated, by name. A legacy parser log line is the
#: case this list exists for: it is written for a log file, not a screen, and
#: translating it is optional. A new entry on this list needs a comment saying
#: why it is exempt; the list is empty because every active entry is translated.
UNTRANSLATED_EXEMPT: Final[frozenset[str]] = frozenset()

#: Msgids that may carry ``#, fuzzy``. Same rule: by name, with a reason.
FUZZY_EXEMPT: Final[frozenset[str]] = frozenset()

#: Words a translation may introduce that the English source does not have.
#: The fused-word check below flags any camel-case token of the French text
#: that the msgid does not carry, because a wrap that drops its space fuses two
#: words into one ("ouvertTaguer"). A translator who legitimately writes a
#: product name the source does not mention belongs on this list, by token.
FUSED_WORD_EXEMPT: Final[frozenset[str]] = frozenset()

#: A capital letter straight after a lowercase one: two words fused into one.
FUSED_WORD = re.compile(r"[a-zà-ÿœæ]+[A-ZÀ-ÞŒÆ][A-Za-zÀ-ÿœæ]*")

#: Punctuation followed immediately by a letter, where French writes a space:
#: a sentence run into the next one ("…lues.La base…"). The semicolon is not
#: checked: Qt's file-dialog filters separate their patterns with ";;".
MISSING_SPACE = {
    "period": re.compile(r"\.[A-ZÀ-ÞŒÆ]"),
    "comma": re.compile(r",[A-Za-zÀ-ÿœæ]"),
    "colon": re.compile(r":[A-Za-zÀ-ÿœæ]"),
}


def _entries(path: Path) -> list[i18n_compile.PoEntry]:
    """The active, non-plural entries of a catalogue, the header excluded."""
    return [entry for entry in i18n_compile.read_entries(path) if entry.msgid and not entry.plural]


def untranslated(path: Path) -> list[str]:
    """Msgids whose msgstr is empty: a French screen would read them as English."""
    return sorted({entry.msgid for entry in _entries(path) if not entry.msgstr} - UNTRANSLATED_EXEMPT)


def fuzzy(path: Path) -> list[str]:
    """Msgids of active entries msgmerge marked ``#, fuzzy``."""
    return sorted({entry.msgid for entry in _entries(path) if entry.fuzzy} - FUZZY_EXEMPT)


def fused_words(path: Path) -> list[tuple[str, str]]:
    """(msgid, token) where the French text fuses two words into one.

    A token that mixes lower and upper case but appears in the msgid too is a
    name the source itself carries -- "PokerTracker", "SwC", "GitHub" -- and is
    left alone; one the source does not have was made by the translation, and a
    line wrap that dropped its space is how that happens.
    """
    found = []
    for entry in _entries(path):
        if not entry.msgstr:
            continue
        for token in set(FUSED_WORD.findall(entry.msgstr)):
            if token not in entry.msgid and token not in FUSED_WORD_EXEMPT:
                found.append((entry.msgid, token))
    return sorted(found)


def missing_spaces(path: Path) -> list[tuple[str, str]]:
    """(msgid, mark) where a sentence runs into the next one without a space."""
    found = []
    for entry in _entries(path):
        if not entry.msgstr:
            continue
        for mark, pattern in MISSING_SPACE.items():
            if pattern.search(entry.msgstr):
                found.append((entry.msgid, mark))
    return sorted(found)


#: What the French catalogue must say, word for word, for every string this
#: catalogue change is responsible for: the 41 translations #1172 asked for,
#: the three translations that carried two wordings run together, and the two
#: strings those wordings were stolen from. Presence is not enough -- #1177
#: pinned the twelve preset strings for the same reason -- so the parsed value
#: is compared with the text, not with the file's shape.
FRENCH_PINNED: Final[dict[str, str]] = {
    "\nSwC is already running (pid {pids}). On macOS the capture tap is loaded only when SwC starts, so this client cannot be newly attached. The raw-file reader will monitor for data; if the archive does not grow, close SwC after the game and start it again through FPDB.": "\nSwC est déjà en cours (pid {pids}). Sur macOS, la sonde de capture n'est chargée qu'au démarrage de SwC : ce client ne peut pas être attaché. Le lecteur de fichiers bruts surveillera les données ; si l'archive ne grossit pas, fermez SwC après la partie et relancez-le depuis FPDB.",
    "\nSwC launched with the capture tap preloaded; waiting for table traffic.": "\nSwC lancé avec la sonde de capture préchargée ; en attente du trafic des tables.",
    "\nSwC raw-file reader started; this alone does not confirm that the client tap is writing.": "\nLecteur de fichiers bruts SwC démarré ; cela ne confirme pas, à lui seul, que la sonde du client écrit.",
    "\nSwC tap built. Linux must start SwC with the capture preload; the raw-file reader alone does not confirm capture.": "\nSonde SwC construite. Sous Linux, SwC doit être démarré avec le préchargement de capture ; le lecteur de fichiers bruts ne confirme pas la capture à lui seul.",
    "%s entries": "%s inscrits",
    "Anonymization incomplete": "Anonymisation incomplète",
    "Archive: {archive}; head: {head}; divider: {divider}": "Archive : {archive} ; en-tête : {head} ; séparateur : {divider}",
    "Back to every value; nothing is loaded until you apply.": "Retour à toutes les valeurs ; rien n'est chargé tant que vous n'avez pas appliqué.",
    "Bookmark the last completed hand of this table, to find it again in the Hand Viewer": "Mettre en favori la dernière main terminée de cette table, pour la retrouver dans la Visionneuse de mains",
    "Clear the raw hand and its analysis": "Efface la main brute et son analyse",
    "Comfortable": "Confortable",
    "Compact": "Compact",
    "Could not bookmark the hand; nothing was saved": "Impossible de mettre la main en favori ; rien n'a été enregistré",
    "Could not save the hand review:\n%s": "Impossible d'enregistrer la revue de main :\n%s",
    "Every hand the filters on the left match": "Toutes les mains que les filtres de gauche retiennent",
    "Export preview": "Aperçu de l’export",
    "File encoding: {encoding}": "Encodage du fichier : {encoding}",
    "Fixture saved to {path}. Review the anonymized text before committing it. If it changes generated statistics, regenerate the stats guide.": "Fixture enregistrée dans {path}. Relisez le texte anonymisé avant de le valider. S'il modifie des statistiques générées, régénérez le guide des stats.",
    "Freeroll": "Freeroll",
    "Half Pot Limit": "Limite demi-pot",
    "Hand fingerprint": "Empreinte de la main",
    "Live parser snapshot": "Instantané du parseur en direct",
    "Mixed games": "Jeux mixtes",
    "New hands are available; refresh pending": "De nouvelles mains sont disponibles ; actualisation en attente",
    "Only the hands you marked as favorites": "Seulement les mains que vous avez marquées comme favorites",
    "Per page:": "Par page :",
    "Prize pool %s": "Dotation %s",
    "Reason": "Raison",
    "Refresh cancelled; activate this tab to retry": "Actualisation annulée ; activez cet onglet pour réessayer",
    "Refresh could not be completed; activate this tab to retry": "L'actualisation n'a pas pu être menée à bout ; activez cet onglet pour réessayer",
    "Refresh failed; activate this tab to retry": "Échec de l'actualisation ; activez cet onglet pour réessayer",
    "Regex match spans": "Plages des correspondances",
    "Show the filter sidebar": "Afficher la barre des filtres",
    "Tag the hands selected here, or the hand this menu was opened on": "Taguer les mains sélectionnées ici, ou la main sur laquelle ce menu a été ouvert",
    "The PokerTracker 4 database could not be read:\n%s": "La base de données de PokerTracker 4 n'a pas pu être lue :\n%s",
    "The filters changed since the results were loaded.": "Les filtres ont changé depuis le chargement des résultats.",
    "The review data could not be read.": "Les données de revue n'ont pas pu être lues.",
    "These real names or account tokens are still present: {values}. Add them to the list or review the text.": "Ces noms réels ou jetons de compte sont encore présents : {values}. Ajoutez-les à la liste ou relisez le texte.",
    "Tournament time: %(elapsed)s / %(total)s": "Temps du tournoi : %(elapsed)s / %(total)s",
    "Which favorite hands to show, by where they are in your review. Not the splash-pot filter.": "Quelles mains favorites afficher, selon leur avancement dans votre revue. Pas le filtre de splash pot.",
    "Yes for hands you marked as favorites, No for the others. A hand counts once however many tags it has.": "Oui pour les mains que vous avez marquées comme favorites, non pour les autres. Une main ne compte qu'une fois, quel que soit le nombre de tags qu'elle porte.",
    "differs": "diffère",
    "matches": "correspond",
    "{name} · {encoding}": "{name} · {encoding}",
    "{structure}{bb} (BB {amount})": "{structure}{bb} (BB {amount})",
    "{title}: none": "{title} : aucune sélection",
    "{total} ({buyin} + {fee})": "{total} ({buyin} + {fee} de frais)",
    # #1187 deck picker / preferences strings (phase 2 + embedding): the wordings
    # this epic owns, pinned so a drift fails the gate until the pin is updated.
    "Back 03": "Dos 03",
    "Back 03 (old)": "Dos 03 (ancien)",
    "Back 04": "Dos 04",
    "Back 04 (old)": "Dos 04 (ancien)",
    "Bordered": "Bordé",
    "Card back": "Dos de carte",
    "Colour": "Couleur",
    "Face-down placeholder (no usable back)": "Face cachée de secours (aucun dos utilisable)",
    "Goodall": "Goodall",
    "List of complete card face sets. Use the up and down arrow keys to change the selection.": "Liste des jeux de faces complets. Utilisez les flèches haut et bas pour changer la sélection.",
    "List of usable card backs. Use the up and down arrow keys to change the selection.": "Liste des dos de cartes utilisables. Utilisez les flèches haut et bas pour changer la sélection.",
    "Preview of the selected deck: A, K, Q, J and the ten at real size, the card back, and an overlapping six-card hand.": "Aperçu du jeu sélectionné : A, K, Q, J et le dix à taille réelle, le dos de carte, et une main de six cartes superposées.",
    "Simple": "Simple",
    "Simple flat four-colour": "Simple quatre couleurs plat",
    "Simple four-colour": "Simple quatre couleurs",
    "Unknown (placeholder)": "Inconnu (secours)",
    "White": "Blanc",
    # #1191 card packs: product names, the same in every language.
    "Pro 4C": "Pro 4C",
    "Solid 4C": "Solid 4C",
    "Jumbo 4C": "Jumbo 4C",
    # #1192 card packs, likewise.
    "Eclipse 4C": "Eclipse 4C",
    "Circuit 4C": "Circuit 4C",
    "Carbon 4C": "Carbon 4C",
    # #1193 card packs, likewise.
    "Riviera 4C": "Riviera 4C",
    "Sundae 4C": "Sundae 4C",
    "Tempo 4C": "Tempo 4C",
    # #1195 card packs, likewise.
    "Orbit 4C": "Orbit 4C",
    "Prism 4C": "Prism 4C",
    "Pop! 4C": "Pop! 4C",
    # #1194 card packs, likewise.
    "Kyoto 4C": "Kyoto 4C",
    "Vitrail 4C": "Vitrail 4C",
    "Rodeo 4C": "Rodeo 4C",
    "Reset": "Réinitialiser",
    # #1820 Configure → Cards and table: replaces the Replayer's deck combo, share box and
    # deck/skin buttons, whose strings left the source with them.
    "Cards and table…": "Cartes et table…",
    "Cards and table": "Cartes et table",
    "Common deck": "Jeu commun",
    "Cash hands": "Mains cash game",
    "Tournament hands": "Mains de tournoi",
    "Use the common deck": "Reprendre le jeu commun",
    "Common deck · {name}": "Jeu commun · {name}",
    "Current behaviour · {name}": "Comportement actuel · {name}",
    "Apply changes: {screens}": "Changements à appliquer : {screens}",
    "No changes": "Aucun changement",
    "Faces: {face_source}. Back: {back_source}.": "Faces : {face_source}. Dos : {back_source}.",
    "Faces and back: {source}.": "Faces et dos : {source}.",
    "The HUD uses the new cards the next time it starts. Until then, its open tables keep their cards; nothing is restarted for you.": "Le HUD utilise les nouvelles cartes à son prochain démarrage. D’ici là, ses tables ouvertes gardent leurs cartes ; rien n’est redémarré à votre place.",
    "The changes were not saved:\n{error}\n\nThey are still here; you can try again.": "Les changements n’ont pas été enregistrés :\n{error}\n\nIls sont toujours là ; vous pouvez réessayer.",
    # #1118 HandShareDialog decision export: the wordings this change owns,
    # pinned so a drift fails the gate until the pin is updated.
    "Copy decision": "Copier la décision",
    "Could not save the image:\n%s": "Impossible d'enregistrer l'image :\n%s",
    "Decision export": "Export de la décision",
    "Decision export included: anonymous PNG %d×%d, forum copy in %s.": "Export de la décision inclus : image PNG anonyme %d×%d et copie de forum en %s.",
    "Decision export not included: %s": "Export de la décision non inclus : %s",
    "Could not save the animation:\n%s": "Impossible d'enregistrer l'animation :\n%s",
    "GIF export cancelled.": "Export GIF annulé.",
    "Rendering decision animation...": "Rendu de l'animation de la décision...",
    "Save GIF...": "Enregistrer en GIF...",
    "Save decision animation": "Enregistrer l'animation de la décision",
    "Saved the decision animation to %s": "Animation de la décision enregistrée dans %s",
    "Save PNG...": "Enregistrer en PNG...",
    "Save decision image": "Enregistrer l'image de la décision",
    "Saved the decision image to %s": "Image de la décision enregistrée dans %s",
    "Show my cards": "Afficher mes cartes",
    "This hand has no replay steps to export.": "Cette main n'a aucune étape de rejeu à exporter.",
    "This step waits for no action: there is no decision to export.": "Cette étape n'attend aucune action : il n'y a pas de décision à exporter.",
    # The replayer's actions and streets, and the viewers' columns (#1116).
    "%(name)s: %(text)s": "%(name)s : %(text)s",
    "%(phase)s (run %(run)s)": "%(phase)s (run %(run)s)",
    "%s (all-in)": "%s (tapis)",
    "%s (wins)": "%s (gagne)",
    "%s all-in": "%s à tapis",
    "+%s splash": "+%s splash",
    "Blinds and antes": "Blindes et antes",
    "Cards dealt": "Cartes distribuées",
    "Deal": "Donne",
    "Draw 1": "Tirage 1",
    "Draw 2": "Tirage 2",
    "Draw 3": "Tirage 3",
    "Fifth": "5e rue",
    "Fifth street": "5e rue",
    "First draw": "Premier tirage",
    "Flags": "Marqueurs",
    "Flop": "Flop",
    "Flop dealt": "Flop distribué",
    "Fourth": "4e rue",
    "Fourth street": "4e rue",
    "HI winner": "Gagnant HI",
    "Hand complete": "Main terminée",
    "HandId": "ID main",
    "LO winner": "Gagnant LO",
    "Nb Players": "Nb joueurs",
    "Net": "Net",
    "Open the selected tournament's hands in a Tourney Viewer tab (Enter)": "Ouvrir les mains du tournoi sélectionné dans un onglet Visionneuse de mains de tournoi (Entrée)",
    "Pause": "Pause",
    "Postflop Action": "Action postflop",
    "Preflop Action": "Action préflop",
    "River": "River",
    "River dealt": "River distribuée",
    "Second": "2e rue",
    "Second draw": "Deuxième tirage",
    "Second street": "2e rue",
    "Seventh": "7e rue",
    "Seventh street": "7e rue",
    "SiteHandId": "ID main (site)",
    "Sixth": "6e rue",
    "Sixth street": "6e rue",
    "Splash": "Splash",
    "Stakes": "Limites",
    "Start of hand": "Début de la main",
    "Third": "3e rue",
    "Third draw": "Troisième tirage",
    "Third street": "3e rue",
    "Total Pot": "Pot total",
    "Tourney Viewer": "Visionneuse de mains de tournoi",
    "Turn": "Turn",
    "Turn dealt": "Turn distribuée",
    "action %(step)s/%(total)s": "action %(step)s/%(total)s",
    "ante": "ante",
    "bets": "mise",
    "big blind": "grosse blinde",
    "both blinds": "deux blindes",
    "bring-in": "bring-in",
    "brings in": "poste le bring-in",
    "calls": "paye",
    "cashout %s": "cashout %s",
    "checks": "check",
    "collected": "gagne",
    "collected %s": "gagne %s",
    "discards": "jette",
    "discards %s": "jette %s",
    "folds": "passe",
    "posts ante": "poste l'ante",
    "posts big blind": "poste la grosse blinde",
    "posts small & big blind": "poste la petite et la grosse blinde",
    "posts small blind": "poste la petite blinde",
    "raises": "relance",
    "raises to %s": "relance à %s",
    "small blind": "petite blinde",
    "splash +%s": "splash +%s",
    "stands pat": "reste servi",
}


def test_no_active_entry_is_left_untranslated() -> None:
    """An empty msgstr falls back to English on a French screen, silently."""
    assert untranslated(FRENCH) == []


def test_no_active_entry_is_marked_fuzzy() -> None:
    """A fuzzy entry is msgmerge's guess, hidden from every completion count.

    The 118 ``#, fuzzy`` lines of the file all sit on obsolete ``#~`` entries,
    which msgfmt ignores; this counts the active ones, and there are none.
    """
    assert fuzzy(FRENCH) == []


def test_no_translation_fuses_two_words() -> None:
    """A wrap that drops its trailing space fuses two words; the parsed value shows it."""
    assert fused_words(FRENCH) == []


def test_no_translation_runs_two_sentences_together() -> None:
    """French writes a space after a period, a comma and a colon."""
    assert missing_spaces(FRENCH) == []


def test_the_french_wording_of_the_strings_this_change_owns_is_pinned() -> None:
    """The exact French text, so a fused or drifted wording fails here."""
    messages = i18n_compile.parse_po(FRENCH)
    assert {message: messages.get(message) for message in FRENCH_PINNED} == FRENCH_PINNED

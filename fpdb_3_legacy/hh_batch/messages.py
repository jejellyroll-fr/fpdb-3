"""What the desktop window says for each finding code and category (#1630).

Every code a stage can emit has its own message and remedy here, so a blocked
batch says what to do. Nothing in these texts quotes a source file: a test
checks that no emitted code is missing.
"""

from __future__ import annotations

from fpdb_3_legacy.i18n import N_

_Text = tuple[str, str]

_REMOVE_FILE = N_("Remove this file from the selection.")
_REPORT_FORMAT = N_("Remove this file, or report the format with a synthetic example. Never share the real file.")
_GET_ORIGINAL = N_("Get the original export from the poker client, then preview again.")
_PREVIEW_AGAIN = N_("Preview the batch again.")
_RETRY = N_("Retry. If it fails again, process fewer files at once.")
_DO_NOT_SHARE = N_("Remove this file from the selection. Do not share a copy of it.")
_CHOOSE_DESTINATION = N_("Choose a new folder or file name outside the selected files.")
_CHECK_MAPPING = N_("Choose another private mapping file, or continue without one.")
_FILL_SELECTION = N_("Change the selection of files or hands, then retry.")
_NOTHING = N_("Nothing to do.")
_CHECK_HERO = N_("Check the Hero name on the Privacy step, then preview again.")
_ONE_ACCOUNT = N_("Process the files of one account at a time.")

_GROUPS: tuple[tuple[tuple[str, ...], str, str], ...] = (
    # Inputs
    (("inventory.broken_link",), N_("A link points to a file that does not exist."), _REMOVE_FILE),
    (("inventory.duplicate_content",), N_("This file has the same content as another one."), _NOTHING),
    (("inventory.empty",), N_("The file is empty."), _REMOVE_FILE),
    (("inventory.inside_output",), N_("The file lies inside the destination."), _CHOOSE_DESTINATION),
    (
        ("inventory.link_outside_selection",),
        N_("A link leads outside the selected folders and was not followed."),
        N_("Add the target file itself if it belongs to the batch."),
    ),
    (
        ("inventory.missing", "inventory.unreadable", "inventory.not_regular_file"),
        N_("The file cannot be read."),
        N_("Check that it exists and that you are allowed to open it."),
    ),
    (
        ("inventory.not_validated",),
        N_("This file was not validated."),
        N_("Fix the problems listed for it, or remove it."),
    ),
    (
        ("inventory.partially_recognised", "inventory.unknown_format", "inventory.undecodable"),
        N_("The file is not recognised as a supported hand history."),
        _REPORT_FORMAT,
    ),
    (("inventory.room_required",), N_("The fixture profile needs a room."), N_("Choose the room on the Privacy step.")),
    (
        ("inventory.room_unknown", "inventory.room_untested"),
        N_("This room is not supported by the chosen profile."),
        _REMOVE_FILE,
    ),
    (("inventory.source_changed",), N_("A source file changed while it was being read."), _PREVIEW_AGAIN),
    (("inventory.too_large",), N_("The file is too large to be processed."), N_("Split the export, then retry.")),
    # Identities
    (("identity.already_anonymized",), N_("The files already look anonymised."), _NOTHING),
    (
        ("identity.ambiguous_hero", "identity.seat_mismatch", "identity.hand_count_mismatch"),
        N_("The players of a hand cannot be told apart with certainty."),
        _GET_ORIGINAL,
    ),
    (
        ("identity.duplicate_identity", "identity.duplicate_seat", "identity.empty_name"),
        N_("Two seats carry the same name, or a seat has no name."),
        N_("This copy was probably masked by another tool. Use the original export."),
    ),
    (
        ("identity.case_variant_names",),
        N_("Some names differ only by their case. They stay distinct players."),
        _NOTHING,
    ),
    (
        ("identity.conflicting_hand_id",),
        N_("Two different hands share one hand number."),
        N_("Remove one of the conflicting exports."),
    ),
    (
        ("identity.hero_absent", "identity.hero_already_named", "identity.hero_unknown"),
        N_("Some hands do not show who the account holder is."),
        N_("Nothing to do, unless you know the Hero and want to enter it."),
    ),
    (
        ("identity.hero_alias_unavailable",),
        N_("A player is already called Hero, so the pseudonym Hero would be ambiguous."),
        N_("Use the original export, or the developer fixture profile for an already masked file."),
    ),
    (
        (
            "identity.hero_not_seated",
            "identity.hero_override_conflict",
            "identity.hero_override_unconfirmed",
            "identity.hero_override_unknown",
        ),
        N_("The Hero entered does not match what the files show."),
        _CHECK_HERO,
    ),
    (("identity.multiple_heroes",), N_("The batch holds hands of more than one account."), _ONE_ACCOUNT),
    (
        (
            "identity.mapping_alias_collision",
            "identity.mapping_alias_is_source_name",
            "identity.mapping_hero_conflict",
            "identity.mapping_invalid",
            "identity.mapping_unreadable",
        ),
        N_("The private mapping does not fit these files."),
        _CHECK_MAPPING,
    ),
    (
        (
            "identity.input_mismatch",
            "identity.seat_not_converted",
            "identity.source_seats_unavailable",
            "identity.unmapped_name",
        ),
        N_("A player could not be matched to a pseudonym."),
        _REPORT_FORMAT,
    ),
    (
        ("identity.module_unavailable", "integrity.module_unavailable", "privacy.module_unavailable"),
        N_("A required check is missing from this installation."),
        N_("Reinstall FPDB. Nothing can be exported without this check."),
    ),
    # Privacy
    (
        ("privacy.alias_invalid", "privacy.alias_missing", "privacy.residual_identifier", "privacy.unsafe_output_name"),
        N_("An identifying value would remain in the copy."),
        _DO_NOT_SHARE,
    ),
    (
        (
            "privacy.ambiguous_line",
            "privacy.malformed_header",
            "privacy.truncated_hand",
            "privacy.unknown_line",
            "privacy.unrecognised_table",
            "privacy.unsupported_content",
            "privacy.invalid_timestamp",
        ),
        N_("A line of the file is not one that can be masked safely."),
        _REPORT_FORMAT,
    ),
    (
        ("privacy.chat_confuses_parser",),
        N_("A chat message quotes a deal and would mislead the Hero detection."),
        N_("Delete that chat line from a copy of the file, or remove the file."),
    ),
    (
        ("privacy.developer_fixture_identifiers_retained",),
        N_("The fixture profile keeps hand, tournament and table numbers, dates and chat."),
        N_("Use the contributor profile for a copy you intend to share."),
    ),
    (("privacy.duplicate_seat",), N_("Two players sit on one seat."), _GET_ORIGINAL),
    (("privacy.duplicate_output_name",), N_("Two files would be written under one name."), _REMOVE_FILE),
    (("privacy.id_conflict",), N_("Hand, tournament or table numbers contradict each other."), _GET_ORIGINAL),
    (
        ("privacy.invalid_time_shift", "privacy.scan_failed", "privacy.transform_failed", "privacy.unknown_profile"),
        N_("The masking could not be completed."),
        _RETRY,
    ),
    (
        ("privacy.reidentification_risk",),
        N_("Cards, amounts and the order of play are kept and may still identify a game."),
        N_("Share the copy only with people you trust."),
    ),
    (
        ("privacy.room_not_supported", "privacy.summary_unsupported", "privacy.unsupported_input"),
        N_("The contributor profile does not support this file yet."),
        _REMOVE_FILE,
    ),
    (
        ("privacy.site_detection_changed",),
        N_("The copy would be read as coming from another poker site."),
        _DO_NOT_SHARE,
    ),
    (("privacy.unsupported_encoding",), N_("The text encoding of the file is not supported."), _GET_ORIGINAL),
    # Integrity
    (
        (
            "integrity.check_failed",
            "integrity.converter_failed",
            "integrity.converter_rejected",
            "integrity.converter_rejected_hands",
            "integrity.no_hands",
            "integrity.output_unreadable",
            "integrity.partial_parse",
            "integrity.parse_order",
            "integrity.missing_field",
            "integrity.unsupported_format",
        ),
        N_("The hands of this file could not all be read and checked."),
        _REPORT_FORMAT,
    ),
    (
        (
            "integrity.fixture_verification_failed",
            "integrity.hand_missing",
            "integrity.hand_duplicated",
            "integrity.hand_added",
            "integrity.hand_count",
            "integrity.hand_count_mismatch",
            "integrity.hand_order",
        ),
        N_("The copy does not hold the same hands as the original."),
        _DO_NOT_SHARE,
    ),
    (
        (
            "integrity.structure",
            "integrity.identifier",
            "integrity.time",
            "integrity.game",
            "integrity.seating",
            "integrity.hero",
            "integrity.blinds",
            "integrity.actions",
            "integrity.cards",
            "integrity.board",
            "integrity.draw",
            "integrity.exchange_missing",
            "integrity.returns",
            "integrity.payouts",
            "integrity.results",
        ),
        N_("The copy would change what happened in a hand."),
        _DO_NOT_SHARE,
    ),
    (
        (
            "integrity.unmapped_player",
            "integrity.unmapped_id",
            "integrity.alias_collision",
            "integrity.id_collision",
        ),
        N_("A player or a number could not be replaced consistently."),
        _DO_NOT_SHARE,
    ),
    (
        ("integrity.summary_unmatched",),
        N_("A tournament summary has no matching hands in the batch."),
        N_("Add the hand history of this tournament, or remove the summary."),
    ),
    (("integrity.duplicate_hand",), N_("The same hand appears twice in the source."), _NOTHING),
    # Saving
    (("save.destination_exists",), N_("The destination already exists."), _CHOOSE_DESTINATION),
    (
        (
            "save.destination_inside_input",
            "save.destination_unavailable",
            "save.destination_unsafe",
            "save.permission_denied",
        ),
        N_("The destination cannot be used."),
        _CHOOSE_DESTINATION,
    ),
    (("save.name_collision", "save.unsafe_name"), N_("Two output names would collide."), _REMOVE_FILE),
    (
        (
            "save.not_ready",
            "save.incomplete_batch",
            "save.staging_changed",
            "save.staging_invalid",
            "save.source_changed",
        ),
        N_("The reviewed copies are no longer complete and up to date."),
        _PREVIEW_AGAIN,
    ),
    (
        (
            "save.mapping_conflict",
            "save.mapping_failed",
            "save.mapping_inside_input",
            "save.mapping_unrelated",
            "save.mapping_unsafe",
        ),
        N_("The private mapping could not be written. Nothing was published."),
        _CHECK_MAPPING,
    ),
    (
        ("save.write_failed",),
        N_("The copies could not be written. Nothing was published."),
        N_("Check the free disk space and the destination, then retry."),
    ),
    # Worker
    (("worker.cancelled",), N_("The processing was cancelled. Nothing was exported."), _NOTHING),
    (
        (
            "worker.bad_result",
            "worker.closed",
            "worker.crashed",
            "worker.engine_failed",
            "worker.internal",
            "worker.io_error",
            "worker.out_of_memory",
            "worker.protocol",
            "worker.staging_not_empty",
            "worker.staging_unavailable",
            "worker.still_running",
            "worker.start_failed",
            "worker.failed",
        ),
        N_("The processing stopped before it finished."),
        _RETRY,
    ),
    # Community package
    (
        ("package.batch_not_ready", "package.file_not_validated", "package.profile_not_packageable"),
        N_("Only a validated contributor batch can be packaged."),
        N_("Preview with the contributor profile and fix every blocking finding first."),
    ),
    (("package.cancelled",), N_("The package was cancelled. No file was written."), _NOTHING),
    (
        ("package.descriptor_rejected", "package.invalid_code", "package.offer_needs_code"),
        N_("The offer text needs a collection code and values from the lists."),
        N_("Choose a code and listed values only."),
    ),
    (
        (
            "package.destination_exists",
            "package.destination_in_input",
            "package.destination_in_repository",
            "package.destination_invalid",
        ),
        N_("The package cannot be written there."),
        _CHOOSE_DESTINATION,
    ),
    (
        (
            "package.empty_selection",
            "package.unknown_file",
            "package.unknown_hand",
            "package.window_across_tournaments",
            "package.window_longer_than_requested",
            "package.window_not_consecutive",
            "package.window_without_game_change",
        ),
        N_("The selection does not fit the requested package."),
        _FILL_SELECTION,
    ),
    (
        (
            "package.extraction_unsupported",
            "package.format_unsupported",
            "package.incomplete_hand",
            "package.unrecognised_heading",
        ),
        N_("Hands cannot be extracted safely from this file."),
        N_("Select the whole file, or leave it out."),
    ),
    (
        (
            "package.hand_count_mismatch",
            "package.output_changed",
            "package.source_changed",
            "package.source_mismatch",
            "package.staged_output_missing",
            "package.unreadable_output",
        ),
        N_("The reviewed copies changed or are missing."),
        _PREVIEW_AGAIN,
    ),
    (
        (
            "package.reopen_failed",
            "package.reparse_failed",
            "package.revalidation_failed",
            "package.unsafe_entry",
            "package.validator_unavailable",
        ),
        N_("The package failed its final check and was discarded."),
        N_("Do not share it. Preview the batch again."),
    ),
    (
        ("package.private_value_found",),
        N_("A value that was masked appears again in a selected file, so no package was made."),
        N_("Leave that file out of the package. Do not share it."),
    ),
    (("package.write_failed",), N_("The package could not be written."), _RETRY),
    (
        ("inventory.failed", "package.failed", "package.list_failed", "package.start_failed", "save.failed"),
        N_("The step could not be completed."),
        _RETRY,
    ),
)

#: Translated text of a finding code: (what happened, what the user can do).
FINDING_TEXTS: dict[str, _Text] = {code: (message, remedy) for codes, message, remedy in _GROUPS for code in codes}

#: Masked and retained categories, by the stable key the policy reports.
CATEGORY_LABELS: dict[str, str] = {
    "account_tokens": N_("account tokens"),
    "action_sequence": N_("order of play"),
    "buy_ins_and_prizes": N_("buy-ins and prizes"),
    "cards": N_("cards"),
    "chat_lines": N_("chat messages"),
    "chip_amounts": N_("chip amounts"),
    "club_names": N_("club names"),
    "connection_events": N_("connection events"),
    "finishing_positions": N_("finishing positions"),
    "game_formats": N_("game formats"),
    "hand_ids": N_("hand numbers"),
    "player_names": N_("player names"),
    "requester_details": N_("requester details"),
    "source_timestamps": N_("original dates and times"),
    "stakes": N_("stakes"),
    "table_ids": N_("table numbers"),
    "ticket_names": N_("ticket names"),
    "time_zone_labels": N_("time zone labels"),
    "timestamps": N_("dates and times"),
    "tournament_ids": N_("tournament numbers"),
    "weekday_and_time_of_day": N_("weekday and time of day"),
}

#: The games of the contributor profile, by the converter's code.
GAME_LABELS: dict[str, str] = {
    "27_3draw": N_("Triple Draw 2-7 Lowball"),
    "holdem": N_("Hold'em"),
    "omahahi": N_("Omaha"),
    "omahahilo": N_("Omaha Hi/Lo"),
    "razz": N_("Razz"),
    "studhi": N_("7 Card Stud"),
    "studhilo": N_("7 Card Stud Hi/Lo"),
}

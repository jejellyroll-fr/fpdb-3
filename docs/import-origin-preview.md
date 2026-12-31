# Offline import origin preview

`preview_stars_origins` inspects PokerStars-format text in memory. It accepts
an optional `SourceDeclaration` for the current selection. The caller owns the
selection and must request a fresh preview whenever it changes. The service
does not save preferences, import hands, update aliases or publish HUD events.

The result contains ordinal positions, reason codes and counts. It contains no
source text, player names or paths. Automatic mode leaves indistinguishable
Stars headers ambiguous. A supported native declaration can produce a declared
result after the converter checks each hand. Contradictory explicit headers
produce conflicts. Converted sources remain unsupported until lossless storage
is available under #1613. A declaration never verifies a source independently.
The confirmed count is reserved for independently verified evidence and is
currently zero.

Pass the database's read-only `stored_hand_identities` method as `lookup_stored`
to include existing rows in duplicate checks. Without it, duplicate checks cover
the selection only. The caller should keep the database snapshot current before
committing an import. Cancellation raises `PreviewCancelled` and returns no
partial result. The preview is limited to 8 Mi characters and 5,000 hands.

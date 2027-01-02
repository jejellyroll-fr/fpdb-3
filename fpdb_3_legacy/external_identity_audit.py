"""Read-only ownership checks for additive external identities."""

from dataclasses import dataclass

from fpdb_3_legacy.external_identity_store import ExternalIdentityConflict, ExternalIdentityStore, IdentityKind


def _integer(value):
    return isinstance(value, int) and not isinstance(value, bool)


@dataclass(frozen=True)
class ExternalOwnershipAudit:
    last_owner_id: int
    owners_checked: int
    mappings_checked: int
    issues: tuple[tuple[int, str], ...]
    done: bool


def _audit_owner(store, kind, owner_query, owner_id, mapping_count):
    if mapping_count > 1000:
        return 0, "too_many_mappings"
    root = store._query(owner_query, (owner_id,))
    if not root:
        return 0, "missing_owner"
    if root[0][1] is None:
        return 0, "missing_owner_site"
    try:
        identities = store.for_owner(kind, owner_id)
    except ExternalIdentityConflict:
        return 0, "invalid_mapping"
    return len(identities), "site_mismatch" if any(i.site_id != root[0][1] for i in identities) else None


def audit_external_ownership_batch(
    store: ExternalIdentityStore, *, kind: IdentityKind, after_owner_id: int, limit: int
) -> ExternalOwnershipAudit:
    """Check mapping ownership and room scope without modifying any rows."""
    if kind not in ("hand", "tournament") or not _integer(after_owner_id) or not 0 <= after_owner_id < 2**63:
        raise ValueError("Invalid external ownership scan")
    if not _integer(limit) or not 1 <= limit <= 1000:
        raise ValueError("Invalid external ownership batch size")
    if kind == "hand":
        scan = "SELECT handId,COUNT(*) FROM HandExternalIds WHERE handId>? GROUP BY handId ORDER BY handId LIMIT ?"
        owner = "SELECT h.id,g.siteId FROM Hands h LEFT JOIN Gametypes g ON g.id=h.gametypeId WHERE h.id=?"
        invalid = "SELECT MIN(handId) FROM HandExternalIds WHERE handId<=0"
    else:
        scan = "SELECT tourneyId,COUNT(*) FROM TourneyExternalIds WHERE tourneyId>? GROUP BY tourneyId ORDER BY tourneyId LIMIT ?"
        owner = "SELECT t.id,tt.siteId FROM Tourneys t LEFT JOIN TourneyTypes tt ON tt.id=t.tourneyTypeId WHERE t.id=?"
        invalid = "SELECT MIN(tourneyId) FROM TourneyExternalIds WHERE tourneyId<=0"
    rows = store._query(scan, (after_owner_id, limit + 1))
    batch = rows[:limit]
    issues = []
    if after_owner_id == 0:
        invalid_id = store._query(invalid, ())[0][0]
        if invalid_id is not None:
            issues.append((invalid_id, "invalid_owner_id"))
    checked = 0
    for owner_id, mapping_count in batch:
        count, issue = _audit_owner(store, kind, owner, owner_id, mapping_count)
        checked += count
        if issue:
            issues.append((owner_id, issue))
    return ExternalOwnershipAudit(
        batch[-1][0] if batch else after_owner_id, len(batch), checked, tuple(issues), len(rows) <= limit
    )

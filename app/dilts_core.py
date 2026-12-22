"""D85–D89 persistence helpers; used by migration and runtime."""

import re
import secrets

from sqlalchemy import select

from .schema_001 import account, member, org
from .schema_005 import plan
from .schema_006 import dilts_session, participant
from .schema_010 import item

LEVELS = (
    "environment",
    "behavior",
    "capabilities",
    "beliefs_values",
    "identity",
    "mission",
)


def roster(db, tid, pid):
    wid = db.scalar(
        select(plan.c.workspace_id).where(plan.c.tenant_id == tid, plan.c.id == pid)
    )
    assigned = set(
        db.scalars(
            select(item.c.assignee_id).where(
                item.c.tenant_id == tid,
                item.c.plan_id == pid,
                item.c.deleted_at.is_(None),
                item.c.assignee_id.is_not(None),
            )
        )
    )
    q = (
        select(member.c.account_id, member.c.ws_role)
        .join(
            org,
            (org.c.tenant_id == member.c.tenant_id)
            & (org.c.account_id == member.c.account_id),
        )
        .join(account, account.c.id == member.c.account_id)
        .where(
            member.c.tenant_id == tid,
            member.c.workspace_id == wid,
            org.c.status == "active",
            account.c.status == "active",
            account.c.operator.is_(False),
        )
    )
    return sorted(
        {
            r.account_id
            for r in db.execute(q)
            if r.ws_role in ("ws_manager", "ws_editor")
            or (
                r.account_id in assigned
                and r.ws_role not in ("ws_guest", "ws_viewer", "ws_commenter")
            )
        }
    )


def seed_roster(db, tid, pid, sid, at, ids=None):
    ids = roster(db, tid, pid) if ids is None else ids
    if ids:
        db.execute(
            participant.insert(),
            [
                dict(tenant_id=tid, session_id=sid, account_id=aid)
                for aid in sorted(set(ids))
            ],
        )
    else:
        db.execute(
            dilts_session.update()
            .where(dilts_session.c.tenant_id == tid, dilts_session.c.id == sid)
            .values(solved_at=at)
        )
    return ids


def anonymize(text, identifiers):
    # Literal case-insensitive boundary matching; never expose metadata or grouping.
    cleaned = re.sub(r"[\w.+-]+@[\w.-]+\.[\w-]+", "[скрыто]", text)
    terms = sorted({x for x in identifiers if x and x.strip()}, key=len, reverse=True)
    if terms:
        pattern = r"(?<!\w)(?:" + "|".join(re.escape(x) for x in terms) + r")(?!\w)"
        cleaned = re.sub(pattern, "[скрыто]", cleaned, flags=re.IGNORECASE)
    return cleaned


def anonymous_entries(rows, identifiers):
    entries = [{"level": r.level, "text": anonymize(r.text, identifiers)} for r in rows]
    secrets.SystemRandom().shuffle(entries)
    return entries

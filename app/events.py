"""Scoped event journal and outbox. Activity contains typed fields, never comment text."""

from time import time_ns

from sqlalchemy import select

from .access import now, one
from .domain import COST, followers, graph, progress
from .harada_acl import clean as clean_mode
from .rights import calculator
from .schema_001 import account, member, org, ws
from .schema_003 import activity, notice, preferences
from .schema_005 import plan
from .schema_010 import item

EVENTS = "assigned dependent_deadline_shifted edit_conflict mentioned status_changed invite_or_role_changed workspace_archived card_stage_changed card_overdue report_submitted acceptance_pending accepted rejected_rework plan_blocked plan_unblocked dilts_assigned dilts_submitted dilts_deadline_missed dilts_rerun".split()


def settings(db, tid, aid):
    row = one(db, preferences, tenant_id=tid, account_id=aid)
    return dict(
        version=row.version if row else 1,
        channels={
            k: (row.settings if row else {}).get(k, dict(in_app=True, telegram=False))
            for k in EVENTS
        },
    )


def rights(db, tid, aid, wid):
    from .harada_acl import access, clean

    if clean() and wid:
        return access(db, tid, aid, wid)
    a = one(db, account, id=aid)
    if not a or a.status != "active":
        return set()
    link = one(db, org, tenant_id=tid, account_id=aid, status="active")
    if a.operator:
        link = dict(tenant_id=tid, account_id=aid, org_role="operator", status="active")
    if not link:
        return set()
    if not wid:
        return {"org"}
    w = one(db, ws, tenant_id=tid, id=wid)
    if not w:
        return set()
    m = one(db, member, tenant_id=tid, workspace_id=wid, account_id=aid)
    return calculator()(a, link, {**w, "grant": m})


def visible(db, n):
    r = rights(db, n.tenant_id, n.account_id, n.workspace_id)
    if not r or (n.restricted and "budget:read" not in r):
        return False
    if n.plan_id:
        p = one(
            db, plan, tenant_id=n.tenant_id, id=n.plan_id, workspace_id=n.workspace_id
        )
        if not p:
            return False
        if p.status == "blocked" and n.event_type != "plan_blocked":
            if n.event_type not in {
                "dilts_assigned",
                "dilts_rerun",
                "dilts_submitted",
                "dilts_deadline_missed",
            }:
                return False
            from .schema_006 import dilts_session, participant

            s = one(
                db,
                dilts_session,
                tenant_id=n.tenant_id,
                plan_id=n.plan_id,
                id=n.payload_json.get("session_id"),
                closed_at=None,
            )
            if not s:
                return False
            if n.event_type in {"dilts_submitted", "dilts_deadline_missed"}:
                if clean_mode():
                    return "dilts:admin" in r
                return bool(
                    one(
                        db,
                        org,
                        tenant_id=n.tenant_id,
                        account_id=n.account_id,
                        org_role="org_admin",
                        status="active",
                    )
                )
            row = one(
                db,
                participant,
                tenant_id=n.tenant_id,
                session_id=s.id,
                account_id=n.account_id,
            )
            return bool(row and row.obliged and not row.excluded)
    return True


def send(db, tid, aid, event, wid=None, pid=None, restricted=False, payload=None):
    if not aid:
        return
    r = rights(db, tid, aid, wid)
    if not r or (restricted and "budget:read" not in r):
        return
    cfg = settings(db, tid, aid)["channels"][event]
    tg = cfg["telegram"] and one(db, account, id=aid).telegram_chat_id
    if not cfg["in_app"] and not tg:
        return
    db.execute(
        notice.insert().values(
            tenant_id=tid,
            account_id=aid,
            event_type=event,
            workspace_id=wid,
            plan_id=pid,
            restricted=restricted,
            created=time_ns(),
            payload_json=payload or {},
            in_app=cfg["in_app"],
            channel_state="queued" if tg else "off",
            due=now(),
        )
    )


def journal(c, wid, pid, action, kind, key, before=None, after=None, restricted=False):
    before = before or {}
    after = after or {}
    changed = {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}
    if changed and changed <= COST:
        restricted = True
    c.db.execute(
        activity.insert().values(
            tenant_id=c.tid,
            workspace_id=wid,
            plan_id=pid,
            actor_id=c.uid,
            created=time_ns(),
            action=action,
            target_kind=kind,
            target_id=key,
            restricted=restricted,
            before_json={k: before.get(k) for k in changed},
            after_json={k: after.get(k) for k in changed},
        )
    )


def history(p, t, key, old, new, action):
    fields = COST | {
        "name",
        "goal",
        "start",
        "end",
        "fact_start",
        "fact_end",
        "status",
        "kanban_stage",
        "rework_count",
        "rework_flag",
        "overdue",
        "assignee_id",
        "severity",
        "owner_id",
        "depends_on",
        "issue_ids",
        "milestone_type",
    }

    def project(x):
        return {k: v for k, v in x.items() if k in fields}

    journal(p.c, p.w.id, p.p.id, action, t.name, key, project(old), project(new))
    if (
        t is item
        and new.get("assignee_id")
        and new["assignee_id"] != old.get("assignee_id")
    ):
        send(p.db, p.c.tid, new["assignee_id"], "assigned", p.w.id, p.p.id)
    if (
        t is item
        and old
        and new
        and any(old.get(f) != new.get(f) for f in ("start", "end"))
    ):
        p.date_changes.add(key)


def tree_snapshot(p):
    rows = p.nodes()
    total, scores = progress(
        p.c.tid,
        p.p.id,
        p.p.revision,
        tuple((k, x.parent_id, x.status) for k, x in rows.items()),
    )
    return {k: (x.status, scores[k], x.assignee_id) for k, x in rows.items()}


def dispatch(p):
    if p.before_tree is None:
        return
    after = tree_snapshot(p)
    changed = set()
    for k, (status, score, aid) in after.items():
        if k in p.before_tree and p.before_tree[k][:2] != (status, score) and aid:
            changed.add(aid)
    for aid in changed:
        send(p.db, p.c.tid, aid, "status_changed", p.w.id, p.p.id)
    if p.date_changes:
        children = graph(after, p.edges())
        affected = set()
        for key in p.date_changes:
            affected.update(followers(key, children))
        for aid in {after[k][2] for k in affected}:
            send(p.db, p.c.tid, aid, "dependent_deadline_shifted", p.w.id, p.p.id)


def membership(c, aid, wid=None):
    send(c.db, c.tid, aid, "invite_or_role_changed", wid)


def archived(c, wid):
    for aid in c.db.scalars(
        select(member.c.account_id).where(
            member.c.tenant_id == c.tid, member.c.workspace_id == wid
        )
    ):
        send(c.db, c.tid, aid, "workspace_archived", wid)

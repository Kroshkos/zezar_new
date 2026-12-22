"""D81, D74. Bounded transactions; every transition/outbox row commits atomically."""

import asyncio
import logging
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from time import time_ns
from zoneinfo import ZoneInfo

from sqlalchemy import and_, bindparam, or_, select

from . import events
from .access import now, one, transaction
from .db import engine
from .domain import progress
from .kanban_rules import automatic, next_tick
from .schema_001 import account, audit, tenant, ws
from .schema_003 import activity, notice
from .schema_005 import plan
from .schema_010 import item


class Outbox:
    """Cache ACL and channel preferences only within the locked transaction."""

    def __init__(self, db, tid):
        self.db = db
        self.tid = tid
        self.access = {}
        self.prefs = {}
        self.rows = []

    def add(self, aid, wid, pid, event):
        if not aid:
            return
        key = (aid, wid)
        if key not in self.access:
            self.access[key] = events.rights(self.db, self.tid, aid, wid)
        if not self.access[key]:
            return
        if aid not in self.prefs:
            self.prefs[aid] = (
                events.settings(self.db, self.tid, aid)["channels"],
                bool(one(self.db, account, id=aid).telegram_chat_id),
            )
        prefs, linked = self.prefs[aid]
        cfg = prefs[event]
        tg = linked and cfg["telegram"]
        if cfg["in_app"] or tg:
            self.rows.append(
                dict(
                    tenant_id=self.tid,
                    account_id=aid,
                    event_type=event,
                    workspace_id=wid,
                    plan_id=pid,
                    restricted=False,
                    created=time_ns(),
                    payload_json={},
                    in_app=cfg["in_app"],
                    channel_state="queued" if tg else "off",
                    due=now(),
                )
            )

    def flush(self):
        if self.rows:
            self.db.execute(notice.insert(), self.rows)


def tenants(at):
    with engine.connect() as db:
        return [
            (t.id, next_tick(at.astimezone(ZoneInfo(t.timezone))))
            for t in db.execute(
                select(tenant).where(tenant.c.status == "active")
            ).mappings()
        ]


def scan(tid, day, batch=40):
    """Chunked indexed scan restricted to due active cards, with durable state as idempotency key."""
    i = item.c
    daystr = day.isoformat()
    tomorrow = (day + timedelta(days=1)).isoformat()
    total = 0
    last_plan = last_id = ""
    while True:
        with contextmanager(transaction)() as db:
            q = (
                select(item, plan.c.workspace_id)
                .join(
                    plan, (i.tenant_id == plan.c.tenant_id) & (i.plan_id == plan.c.id)
                )
                .join(
                    ws,
                    (ws.c.tenant_id == plan.c.tenant_id)
                    & (ws.c.id == plan.c.workspace_id),
                )
                .join(tenant, tenant.c.id == i.tenant_id)
                .where(
                    i.tenant_id == tid,
                    or_(
                        i.plan_id > last_plan,
                        and_(i.plan_id == last_plan, i.id > last_id),
                    ),
                    i.kind == "activity",
                    i.deleted_at.is_(None),
                    i.start.is_not(None),
                    i.end.is_not(None),
                    plan.c.kanban_enabled.is_(True),
                    plan.c.status == "active",
                    ws.c.status == "active",
                    tenant.c.status == "active",
                    or_(
                        and_(i.kanban_stage == "planned", i.start <= tomorrow),
                        and_(i.kanban_stage == "initiation", i.start <= daystr),
                        and_(i.kanban_stage == "implementation", i.end <= tomorrow),
                        and_(
                            i.kanban_stage == "reporting",
                            i.end < daystr,
                            i.overdue.is_(False),
                        ),
                    ),
                )
                .order_by(i.plan_id, i.id)
                .limit(batch)
            )
            rows = db.execute(q).mappings().all()
            if not rows:
                break
            last_plan, last_id = rows[-1].plan_id, rows[-1].id
            total += len(rows)
            outbox = Outbox(db, tid)
            grouped = defaultdict(list)
            history, audit_rows = [], []
            plan_ids = set()
            status_changes = defaultdict(dict)
            for x in rows:
                current = dict(x)
                delta = {}
                for event, values in automatic(current, day):
                    changed = {k: v for k, v in values.items() if current[k] != v}
                    if not changed:
                        continue
                    history.append(
                        dict(
                            tenant_id=tid,
                            workspace_id=x.workspace_id,
                            plan_id=x.plan_id,
                            created=time_ns(),
                            actor_id="system",
                            action=event,
                            target_kind="plan_item",
                            target_id=x.id,
                            before_json={k: current[k] for k in changed},
                            after_json=changed,
                            restricted=False,
                        )
                    )
                    audit_rows.append(
                        dict(
                            tenant_id=tid,
                            actor_id="system",
                            action=event,
                            target=x.id,
                            at=time_ns(),
                            meta_json={
                                "plan_id": x.plan_id,
                                "stage": values.get("kanban_stage"),
                            },
                        )
                    )
                    current.update(changed)
                    delta.update(changed)
                    outbox.add(x.assignee_id, x.workspace_id, x.plan_id, event)
                if delta:
                    if current["status"] != x.status:
                        status_changes[x.plan_id][x.id] = current["status"]
                    delta.update(author_id="system", version=x.version + 1)
                    keys = tuple(sorted(delta))
                    grouped[keys].append(
                        {
                            **{
                                "scope_tid": tid,
                                "scope_pid": x.plan_id,
                                "scope_id": x.id,
                                "old_version": x.version,
                            },
                            **{"set_" + k: v for k, v in delta.items()},
                        }
                    )
                    plan_ids.add(x.plan_id)
            # Notify assigned ancestors when their computed D43 progress changes.
            for pid, statuses in status_changes.items():
                tree = db.execute(
                    select(i.id, i.parent_id, i.status, i.assignee_id).where(
                        i.tenant_id == tid, i.plan_id == pid, i.deleted_at.is_(None)
                    )
                ).all()
                before = tuple((x.id, x.parent_id, x.status) for x in tree)
                after = tuple(
                    (x.id, x.parent_id, statuses.get(x.id, x.status)) for x in tree
                )
                _, old = progress(tid, pid, 0, before)
                _, new = progress(tid, pid, 0, after)
                wid = next(x.workspace_id for x in rows if x.plan_id == pid)
                for aid in {
                    x.assignee_id
                    for x in tree
                    if old[x.id] != new[x.id] or x.id in statuses
                }:
                    outbox.add(aid, wid, pid, "status_changed")
            for keys, values in grouped.items():
                stmt = (
                    item.update()
                    .where(
                        i.tenant_id == bindparam("scope_tid"),
                        i.plan_id == bindparam("scope_pid"),
                        i.id == bindparam("scope_id"),
                        i.version == bindparam("old_version"),
                    )
                    .values(**{k: bindparam("set_" + k) for k in keys})
                )
                result = db.execute(stmt, values)
                if result.rowcount != len(values):
                    raise RuntimeError("D81 concurrent version change; retry next tick")
            if history:
                db.execute(activity.insert(), history)
                db.execute(audit.insert(), audit_rows)
            if plan_ids:
                db.execute(
                    plan.update()
                    .where(plan.c.tenant_id == tid, plan.c.id.in_(plan_ids))
                    .values(revision=plan.c.revision + 1, author_id="system")
                )
            outbox.flush()
    return total


def run_due(at=None, previous=None):
    """Startup catch-up; pass a worker-local ledger to skip already completed daily scans."""
    at = at or datetime.now(timezone.utc)
    total = 0
    for tid, day in tenants(at):
        if previous is not None and previous.get(tid) == day:
            continue
        total += scan(tid, day)
        if previous is not None:
            previous[tid] = day
    return total


async def worker():
    previous = {}
    while True:
        try:
            await asyncio.to_thread(run_due, previous=previous)
        except Exception:
            logging.getLogger("caesar.scheduler").exception(
                "Kanban catch-up failed; will retry"
            )
        await asyncio.sleep(10)

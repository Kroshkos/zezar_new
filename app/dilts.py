"""И6 / §14. Current-attempt-only API. No text in notifications, audit or progress."""

import asyncio
import logging
from contextlib import contextmanager
from typing import Annotated, Literal

from fastapi import APIRouter
from pydantic import Field
from sqlalchemy import select

from . import events
from .access import Auth, check, now, one, record, transaction
from .dilts_core import LEVELS, anonymous_entries, seed_roster
from .execution import admins, current_session, dilts_enabled
from .harada_acl import approvers, clean
from .orgs import Body, Version
from .plans import Plan
from .schema_001 import account, org, tenant, uid, ws
from .schema_005 import plan
from .schema_006 import answer, dilts_session, participant

router = APIRouter(tags=["И6 · Дилтс"])
BASE = "/plans/{plan_id}"
Level = Literal[
    "environment", "behavior", "capabilities", "beliefs_values", "identity", "mission"
]


class Stamp(Version):
    session_id: str


class Draft(Stamp):
    text: str


class AnswerBody(Body):
    level: Level
    text: str


class Submit(Stamp):
    answers: Annotated[list[AnswerBody], Field(min_length=6, max_length=6)]
    checklist_confirmed: Literal[True]


class Reason(Stamp):
    reason: Annotated[str, Field(min_length=1)]


class Repeat(Stamp):
    comment: Annotated[str, Field(min_length=1)]


def load(pid, c, write=False):
    p = Plan.for_dilts(pid, c)
    check(dilts_enabled(), 422, "Дилтс отключён [A17]")
    s = current_session(p)
    if write:
        check(
            p.w.status == "active"
            and c.company.status == "active"
            and not c.s.impersonated
        )
    return p, s


def rows(db, tid, sid):
    return (
        db.execute(
            select(participant).where(
                participant.c.tenant_id == tid, participant.c.session_id == sid
            )
        )
        .mappings()
        .all()
    )


def personal(p, s):
    r = one(p.db, participant, tenant_id=p.c.tid, session_id=s.id, account_id=p.c.uid)
    check(
        r and r.obliged and not r.excluded, 403, "Вы не входите в обязательный состав"
    )
    return r


def admin(p):
    check("dilts:admin" in p.rights if clean() else p.c.role == "org_admin", 403)


def version(row, b, s):
    check(
        b.session_id == s.id and b.version == row.version,
        409,
        "Сессия или версия изменилась",
    )


def update(db, t, row, **values):
    result = db.execute(
        t.update()
        .where(
            t.c.tenant_id == row.tenant_id, t.c.id == row.id, t.c.version == row.version
        )
        .values(**values, version=row.version + 1)
    )
    check(result.rowcount == 1, 409, "Версия изменилась")


def public_session(s):
    return dict(
        session_id=s.id,
        version=s.version,
        attempt=s.attempt,
        deadline_at=s.deadline_at,
        solved=s.solved_at is not None,
        overdue=now() >= s.deadline_at and s.solved_at is None,
    )


def notify(db, tid, wid, pid, sid, event, ids, **data):
    for aid in set(ids):
        events.send(db, tid, aid, event, wid, pid, payload={"session_id": sid, **data})


def progress_update(p, s):
    # All mutations are serialized within writer transaction; session version changes with progress.
    pending = any(
        r.obliged and not r.excluded and r.submitted_at is None
        for r in rows(p.db, p.c.tid, s.id)
    )
    update(
        p.db, dilts_session, s, solved_at=None if pending else (s.solved_at or now())
    )


def own_view(p, s, r):
    a = (
        p.db.execute(
            select(answer).where(
                answer.c.tenant_id == p.c.tid,
                answer.c.session_id == s.id,
                answer.c.account_id == p.c.uid,
            )
        )
        .mappings()
        .all()
    )
    return dict(
        **{k: v for k, v in public_session(s).items() if k != "version"},
        version=r.version,
        submitted=r.submitted_at is not None,
        rerun_comment=s.rerun_comment,
        answers={x.level: x.text for x in a},
        levels=list(LEVELS),
    )


@router.get(BASE + "/dilts")
def progress(plan_id: str, c=Auth):
    p, s = load(plan_id, c)
    check(
        (("dilts:admin" in p.rights) if clean() else c.role == "org_admin")
        or "dilts:completion" in p.rights,
        403,
    )
    result = []
    for r in rows(p.db, c.tid, s.id):
        a = one(p.db, account, id=r.account_id)
        entry = dict(
            account_id=r.account_id,
            display_name=a.display_name if a else "Удалённый участник",
            submitted=r.submitted_at is not None,
            excluded=r.excluded,
        )
        if "dilts:admin" in p.rights if clean() else c.role == "org_admin":
            entry["exclude_reason"] = r.exclude_reason
            entry["accessible"] = bool(events.rights(p.db, c.tid, r.account_id, p.w.id))
        result.append(entry)
    return dict(**public_session(s), participants=result)


@router.get(BASE + "/dilts/my")
def my(plan_id: str, c=Auth):
    p, s = load(plan_id, c)
    return own_view(p, s, personal(p, s))


@router.put(BASE + "/dilts/my/levels/{level}")
def draft(plan_id: str, level: Level, b: Draft, c=Auth):
    p, s = load(plan_id, c, True)
    r = personal(p, s)
    version(r, b, s)
    check(r.submitted_at is None, 422, "Ответы уже отправлены")
    a = one(
        p.db, answer, tenant_id=c.tid, session_id=s.id, account_id=c.uid, level=level
    )
    values = dict(text=b.text, chars=len(b.text), updated_at=now())
    if a:
        update(p.db, answer, a, **values)
    else:
        p.db.execute(
            answer.insert().values(
                tenant_id=c.tid,
                session_id=s.id,
                account_id=c.uid,
                level=level,
                **values,
            )
        )
    update(p.db, participant, r)
    return dict(session_id=s.id, version=r.version + 1, level=level, chars=len(b.text))


@router.post(BASE + "/dilts/my/submit")
def submit(plan_id: str, b: Submit, c=Auth):
    p, s = load(plan_id, c, True)
    r = personal(p, s)
    version(r, b, s)
    check(r.submitted_at is None, 422, "Ответы уже отправлены")
    data = {a.level: a.text for a in b.answers}
    check(
        set(data) == set(LEVELS) and all(len(t.strip()) >= 100 for t in data.values()),
        422,
        "Нужны шесть ответов по 100 символов",
    )
    at = now()
    for level, text in data.items():
        a = one(
            p.db,
            answer,
            tenant_id=c.tid,
            session_id=s.id,
            account_id=c.uid,
            level=level,
        )
        values = dict(text=text, chars=len(text), updated_at=at, submitted_at=at)
        if a:
            update(p.db, answer, a, **values)
        else:
            p.db.execute(
                answer.insert().values(
                    tenant_id=c.tid,
                    session_id=s.id,
                    account_id=c.uid,
                    level=level,
                    **values,
                )
            )
    update(p.db, participant, r, submitted_at=at)
    progress_update(p, s)
    # No answer text, level IDs, timestamps or participant mapping in notification payload.
    notify(p.db, c.tid, p.w.id, p.p.id, s.id, "dilts_submitted", admins(p))
    c.log("dilts.submit", p.p.id, session_id=s.id)
    return dict(submitted=True, session_id=s.id, version=r.version + 1)


@router.get(BASE + "/dilts/answers")
def pool(plan_id: str, c=Auth):
    p, s = load(plan_id, c)
    admin(p)
    check(s.solved_at is not None, 422, "Пул доступен только после решения")
    accepted = {
        r.account_id
        for r in rows(p.db, c.tid, s.id)
        if r.submitted_at is not None and not r.excluded and r.obliged
    }
    q = select(answer).where(
        answer.c.tenant_id == c.tid,
        answer.c.session_id == s.id,
        answer.c.account_id.in_(accepted),
        answer.c.submitted_at.is_not(None),
    )
    # Known tenant identities only; include historical participants even if access revoked.
    ids = set(
        p.db.scalars(select(org.c.account_id).where(org.c.tenant_id == c.tid))
    ) | {r.account_id for r in rows(p.db, c.tid, s.id)}
    identifiers = set(ids)
    for a in p.db.execute(select(account).where(account.c.id.in_(ids))).mappings():
        identifiers.update([a.display_name, a.email, a.yandex_sub])
        identifiers.update(a.display_name.split())
    entries = anonymous_entries(p.db.execute(q).mappings().all(), identifiers)
    return dict(
        attempt=s.attempt,
        entries=entries,
        authors_hidden=True,
        warning="При одном сдавшем авторство может быть очевидно."
        if len(accepted) == 1
        else None,
    )


@router.post(BASE + "/block/extend")
def extend(plan_id: str, b: Stamp, c=Auth):
    p, s = load(plan_id, c, True)
    admin(p)
    version(s, b, s)
    check(s.solved_at is None, 422, "Сессия уже решена")
    update(p.db, dilts_session, s, deadline_at=s.deadline_at + 86400)
    c.log("dilts.extend", p.p.id, session_id=s.id, deadline_at=s.deadline_at + 86400)
    return public_session(current_session(p))


@router.post(BASE + "/block/participants/{acc}/exclude")
def exclude(plan_id: str, acc: str, b: Reason, c=Auth):
    p, s = load(plan_id, c, True)
    admin(p)
    version(s, b, s)
    check(s.solved_at is None, 422, "Решённая попытка неизменна")
    r = one(p.db, participant, tenant_id=c.tid, session_id=s.id, account_id=acc)
    check(r, 404)
    check(not r.excluded, 422, "Участник уже исключён")
    update(p.db, participant, r, excluded=True, exclude_reason=b.reason)
    progress_update(p, s)
    c.log("dilts.exclude", p.p.id, session_id=s.id, account_id=acc, reason=b.reason)
    return public_session(current_session(p))


@router.post(BASE + "/dilts/rerun")
def rerun(plan_id: str, b: Repeat, c=Auth):
    p, s = load(plan_id, c, True)
    admin(p)
    version(s, b, s)
    check(s.solved_at is not None, 422, "Сначала завершите текущую попытку")
    ids = [
        r.account_id for r in rows(p.db, c.tid, s.id) if r.obliged and not r.excluded
    ]
    at = now()
    update(p.db, dilts_session, s, closed_at=at)
    sid = uid()
    p.db.execute(
        dilts_session.insert().values(
            id=sid,
            tenant_id=c.tid,
            plan_id=p.p.id,
            item_id=s.item_id,
            attempt=s.attempt + 1,
            created_by=c.uid,
            created_at=at,
            deadline_at=at + 86400,
            rerun_comment=b.comment,
        )
    )
    seed_roster(p.db, c.tid, p.p.id, sid, at, ids)
    notify(p.db, c.tid, p.w.id, p.p.id, sid, "dilts_rerun", ids)
    c.log(
        "dilts.rerun",
        p.p.id,
        session_id=sid,
        previous_session_id=s.id,
        comment=b.comment,
    )
    return public_session(current_session(p))


def reminders(at=None):
    """Durably mark each scheduled reminder and each distinct deadline escalation."""
    if not dilts_enabled():
        return 0
    at = now() if at is None else at
    count = 0
    # one write transaction per session: prevents duplicate marks/outbox rows
    from .db import engine

    with engine.connect() as db:
        ids = db.execute(
            select(dilts_session.c.tenant_id, dilts_session.c.id).where(
                dilts_session.c.closed_at.is_(None), dilts_session.c.solved_at.is_(None)
            )
        ).all()
    for tid, sid in ids:
        with contextmanager(transaction)() as db:
            s = one(
                db, dilts_session, tenant_id=tid, id=sid, closed_at=None, solved_at=None
            )
            if not s:
                continue
            p = one(db, plan, tenant_id=tid, id=s.plan_id, status="blocked")
            if (
                not p
                or not one(db, ws, tenant_id=tid, id=p.workspace_id, status="active")
                or not one(db, tenant, id=tid, status="active")
            ):
                continue
            pending = [
                r.account_id
                for r in rows(db, tid, sid)
                if r.obliged and not r.excluded and r.submitted_at is None
            ]
            if not pending:
                continue
            mask = s.reminder_mask
            values = {}
            if at >= s.deadline_at:
                if s.escalated_deadline != s.deadline_at:
                    recipients = (
                        approvers(db, tid, p.workspace_id)
                        if clean()
                        else db.scalars(
                            select(org.c.account_id).where(
                                org.c.tenant_id == tid,
                                org.c.org_role == "org_admin",
                                org.c.status == "active",
                            )
                        ).all()
                    )
                    notify(
                        db,
                        tid,
                        p.workspace_id,
                        p.id,
                        sid,
                        "dilts_deadline_missed",
                        recipients,
                    )
                    values["escalated_deadline"] = s.deadline_at
                    record(
                        db, tid, "system", "dilts.deadline_missed", p.id, session_id=sid
                    )
                    count += 1
            else:
                for bit, h in enumerate((6, 18, 23)):
                    if at >= s.created_at + h * 3600 and not mask & (1 << bit):
                        notify(
                            db,
                            tid,
                            p.workspace_id,
                            p.id,
                            sid,
                            "dilts_assigned",
                            pending,
                            reminder_hours=h,
                        )
                        mask |= 1 << bit
                        count += 1
                if mask != s.reminder_mask:
                    values["reminder_mask"] = mask
            if values:
                update(db, dilts_session, s, **values)
    return count


async def worker():
    while True:
        try:
            await asyncio.to_thread(reminders)
        except Exception:
            logging.getLogger("caesar.dilts").exception("D88 reminder scan failed")
        await asyncio.sleep(10)

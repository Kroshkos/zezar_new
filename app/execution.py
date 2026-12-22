"""И5 §13, §15.1, D72–D84. All card operations use the scoped Plan guard."""

import os
from datetime import datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter
from pydantic import Field, StrictInt
from sqlalchemy import func, select

from . import events
from .access import Auth, Page, check, now, one
from .discussion import file_info
from .harada_acl import approvers, clean
from .kanban_rules import STAGES, automatic, next_tick, shift_dates, stage_values
from .orgs import Name, Version
from .plans import P, Plan
from .schema_001 import member, org, uid, ws
from .schema_003 import attachment, comment
from .schema_005 import (
    board_settings,
    card,
    item,
    plan,
    report,
    report_file,
    rework,
)
from .schema_006 import dilts_session

router = APIRouter(tags=["И5 · Исполнение"])
BASE = "/plans/{plan_id}"
CARD = BASE + "/cards/{item_id}"


class Visibility(Version):
    scope: Literal["workspace", "personal"]
    show_planned: bool | None = None
    show_done: bool | None = None


class Transition(Version):
    stage: Literal[
        "planned", "initiation", "implementation", "reporting", "acceptance", "done"
    ]


class Submit(Version):
    text: Annotated[str, Field(min_length=1)]
    attachment_ids: list[Name] = Field(default_factory=list)


class Reject(Version):
    shift_days: Annotated[StrictInt, Field(ge=1, le=365)]
    reason: Annotated[str, Field(min_length=5, max_length=2000)]


class Unblock(Version):
    shift_days: Annotated[StrictInt, Field(ge=1, le=365)]
    reason: Annotated[str, Field(min_length=5)]
    force: bool = False
    session_id: str | None = None
    session_version: int | None = None


def today(p):
    return datetime.now(ZoneInfo(p.c.company.timezone)).date()


def enabled(p, write=False):
    check("board:read" in p.rights)
    check(p.p.kanban_enabled, 422, "Сначала включите исполнение плана")
    if write:
        check(p.p.status == "active" and p.w.status == "active")


def activity_card(p, id, write=False):
    enabled(p, write)
    row = p.get(item, id)
    check(row.kind == "activity", 404)
    return row


def executor(p, row):
    return (
        row.assignee_id == p.c.uid
        and bool({"report", "report:own"} & p.rights)
        and not p.c.op
    )


def admin(p):
    check("accept" in p.rights if clean() else p.c.role == "org_admin")


def admins(p):
    if clean():
        return approvers(p.db, p.c.tid, p.w.id)
    return p.db.scalars(
        select(org.c.account_id).where(
            org.c.tenant_id == p.c.tid,
            org.c.org_role == "org_admin",
            org.c.status == "active",
        )
    ).all()


def team(p):
    return set(admins(p)) | set(
        p.db.scalars(
            select(member.c.account_id).where(
                member.c.tenant_id == p.c.tid,
                member.c.workspace_id == p.w.id,
                member.c.ws_role != "ws_guest",
            )
        )
    )


def notify(p, event, recipients):
    for aid in set(recipients):
        events.send(p.db, p.c.tid, aid, event, p.w.id, p.p.id)


def scoped(p, t):
    return select(t).where(t.c.tenant_id == p.c.tid, t.c.plan_id == p.p.id)


def meta_update(p, row, **values):
    q = card.c.tenant_id == p.c.tid, card.c.plan_id == p.p.id, card.c.item_id == row.id
    old = p.db.execute(select(card).where(*q)).mappings().first()
    if old:
        p.db.execute(
            card.update().where(*q).values(**values, version=card.c.version + 1)
        )
    else:
        p.db.execute(
            card.insert().values(
                tenant_id=p.c.tid, plan_id=p.p.id, item_id=row.id, **values
            )
        )


def count(p, table, row=None):
    q = scoped(p, table)
    if row:
        q = q.where(table.c.item_id == row.id)
    return p.db.scalar(select(func.count()).select_from(q.subquery()))


def has_history(p, row):
    return row.kanban_stage not in (None, "planned") or bool(
        count(p, report, row) or count(p, rework, row)
    )


def apply_stage(p, row, stage, **extra):
    values = stage_values(row, stage, today(p))
    if extra.get("rework_flag"):
        values.pop("fact_start", None)  # D82 — фактические даты неизменны при доработке
    values.update(extra)
    result = p.update(item, row, row.version, values)
    notify(p, "card_stage_changed", [row.assignee_id])
    return result


def activate(p, version):
    p.write("members")
    p.verify(p.p, version, ["kanban_enabled"])
    check(not p.p.kanban_enabled, 422, "Контур исполнения уже включён")
    for row in p.rows(item, kind="activity"):
        # Existing completed work is not reopened, per confirmed activation rule.
        if row.status == "done":
            values = {"kanban_stage": "done"}
        else:
            current = dict(
                row,
                kanban_stage="planned",
                status="not_started",
                reason=None,
                overdue=False,
            )
            values = {
                k: current[k] for k in ("kanban_stage", "status", "reason", "overdue")
            }
            for event, change in automatic(
                current, next_tick(datetime.now(ZoneInfo(p.c.company.timezone)))
            ):
                values.update(change)
                notify(p, event, [row.assignee_id])
        p.update(item, row, row.version, values)
    out = p.update(plan, p.p, version, {"kanban_enabled": True})
    p.bump("kanban.enable", p.p.id)
    return dict(out, revision=out["revision"] + 1)


def settings_get(p):
    def row(owner):
        x = one(
            p.db,
            board_settings,
            tenant_id=p.c.tid,
            workspace_id=p.w.id,
            owner_key=owner,
        )
        return (
            {k: x[k] for k in ("version", "show_planned", "show_done")}
            if x
            else {"version": 1, "show_planned": None, "show_done": None}
        )

    shared, personal = row("workspace"), row(p.c.uid)
    return dict(
        workspace=shared,
        personal=personal,
        effective={
            k: bool(personal[k] if personal[k] is not None else shared[k])
            for k in ("show_planned", "show_done")
        },
    )


@router.get(BASE + "/board")
def board(p=P):
    check("board:read" in p.rights)
    settings = settings_get(p)
    cards = []
    if p.p.kanban_enabled:
        nodes = p.nodes()
        children = {}
        for x in nodes.values():
            if x.kind == "milestone":
                children.setdefault(x.parent_id, []).append(x)
        for x in nodes.values():
            if x.kind != "activity":
                continue
            row = p.public(x)
            row["milestones"] = [p.public(m) for m in children.get(x.id, [])]
            row["can_report"] = bool(
                executor(p, x)
                and p.w.status == "active"
                and p.p.status == "active"
                and not p.c.s.impersonated
            )
            row["can_accept"] = bool(
                ("accept" in p.rights if clean() else p.c.role == "org_admin")
                and (not clean() or x.assignee_id != p.c.uid)
                and p.w.status == "active"
                and p.p.status == "active"
                and not p.c.s.impersonated
            )
            if "members:read" not in p.rights:
                row.pop("assignee_id", None)
                for m in row["milestones"]:
                    m.pop("assignee_id", None)
            cards.append(row)
    visible = [
        s
        for s in STAGES
        if s not in ("planned", "done") or settings["effective"]["show_" + s]
    ]
    return dict(
        enabled=p.p.kanban_enabled,
        version=p.p.version,
        revision=p.p.revision,
        stages=visible,
        settings=settings,
        cards=cards,
    )


@router.patch(BASE + "/board/settings")
def visibility(b: Visibility, p=P):
    check("board:read" in p.rights)
    check(p.w.status == "active" and p.p.status == "active")
    if b.scope == "workspace":
        p.write("members")
    owner = "workspace" if b.scope == "workspace" else p.c.uid
    values = b.model_dump(exclude_unset=True, exclude={"scope", "version"})
    check(values, 422)
    old = one(
        p.db, board_settings, tenant_id=p.c.tid, workspace_id=p.w.id, owner_key=owner
    )
    current = settings_get(p)[b.scope]
    check(
        b.version == current["version"],
        409,
        "Версия настроек изменилась",
        dict(current=current, conflicts=list(values)),
    )
    if old:
        p.c.update(board_settings, old, b.version, **values)
    else:
        p.db.execute(
            board_settings.insert().values(
                tenant_id=p.c.tid,
                workspace_id=p.w.id,
                owner_key=owner,
                version=2,
                **values,
            )
        )
    return settings_get(p)


@router.post(CARD + "/transition")
def transition(item_id: str, b: Transition, p=P):
    row = activity_card(p, item_id, True)
    check(executor(p, row))
    p.verify(row, b.version, ["kanban_stage"])
    check(
        row.kanban_stage == "implementation" and b.stage == "reporting",
        422,
        "Ручной переход разрешён только из Реализации в Отчётность",
    )
    result = apply_stage(p, row, "reporting")
    p.bump("card.transition", row.id)
    return result


def attachments_for(p, ids):
    if not ids:
        return []
    # Revalidate ACL on both submission and every read, including the budget-field restriction.
    f = attachment.c
    q = (
        select(attachment)
        .join(
            comment,
            (f.tenant_id == comment.c.tenant_id) & (f.comment_id == comment.c.id),
        )
        .where(
            f.tenant_id == p.c.tid,
            f.workspace_id == p.w.id,
            comment.c.plan_id == p.p.id,
            comment.c.workspace_id == p.w.id,
            comment.c.deleted_at.is_(None),
            f.deleted_at.is_(None),
            f.id.in_(ids),
        )
    )
    if not p.money:
        q = q.where(comment.c.restricted.is_(False))
    # Target ACL includes whether the referenced item/issue still exists.
    from .discussion import load

    allowed = []
    for value in p.db.execute(q).mappings():
        try:
            load(p.c, value.comment_id)
        except Exception as exc:
            from fastapi import HTTPException

            if isinstance(exc, HTTPException) and exc.status_code in (403, 404):
                continue
            raise
        allowed.append(file_info(value))
    return allowed


@router.get(CARD + "/report")
def reports(item_id: str, p=P, page=Page):
    row = activity_card(p, item_id)

    def present(r):
        out = {k: r[k] for k in ("id", "version", "text", "attempt", "submitted_at")}
        if "members:read" in p.rights:
            out["author_id"] = r.author_id
        ids = p.db.scalars(
            select(report_file.c.attachment_id).where(
                report_file.c.tenant_id == p.c.tid, report_file.c.report_id == r.id
            )
        ).all()
        out["attachments"] = attachments_for(p, ids)
        return out

    return page(
        p.db,
        scoped(p, report)
        .where(report.c.item_id == row.id)
        .order_by(report.c.attempt.desc()),
        present,
    )


@router.post(CARD + "/report")
def submit(item_id: str, b: Submit, p=P):
    row = activity_card(p, item_id, True)
    check(executor(p, row))
    p.verify(row, b.version, ["kanban_stage"])
    check(row.kanban_stage == "reporting", 422, "Отчёт сдаётся из Отчётности")
    check(len(set(b.attachment_ids)) == len(b.attachment_ids), 422)
    attachments = attachments_for(p, b.attachment_ids)
    check(len(attachments) == len(b.attachment_ids), 404)
    key, at = uid(), now()
    p.db.execute(
        report.insert().values(
            id=key,
            tenant_id=p.c.tid,
            plan_id=p.p.id,
            item_id=row.id,
            author_id=p.c.uid,
            text=b.text,
            attempt=count(p, report, row) + 1,
            submitted_at=at,
        )
    )
    for f in attachments:
        p.db.execute(
            report_file.insert().values(
                tenant_id=p.c.tid, report_id=key, attachment_id=f["id"]
            )
        )
    meta_update(p, row, report_submitted_at=at)
    result = apply_stage(p, row, "acceptance", overdue=False)
    notify(p, "report_submitted", [row.assignee_id])
    notify(p, "acceptance_pending", admins(p))
    p.bump("report.submit", row.id)
    return dict(card=result, report_id=key)


@router.get("/acceptance/queue")
def queue(c=Auth, page=Page):
    c.scope()
    if not clean():
        check(c.role == "org_admin")
    i = item.c
    q = (
        select(
            i.id,
            i.plan_id,
            i.name,
            i.start,
            i.end,
            i.version,
            i.assignee_id,
            i.rework_count,
            plan.c.name.label("plan_name"),
            plan.c.workspace_id,
            ws.c.name.label("workspace_name"),
        )
        .join(plan, (i.tenant_id == plan.c.tenant_id) & (i.plan_id == plan.c.id))
        .join(
            ws, (ws.c.id == plan.c.workspace_id) & (ws.c.tenant_id == plan.c.tenant_id)
        )
        .where(
            i.tenant_id == c.tid,
            i.kind == "activity",
            i.deleted_at.is_(None),
            i.kanban_stage == "acceptance",
            plan.c.status == "active",
            plan.c.kanban_enabled.is_(True),
            ws.c.status == "active",
        )
        .order_by(i.id)
    )
    if clean():
        ids = [
            w.id
            for w in c.db.execute(c.query(ws)).mappings()
            if "accept" in c.rights(w)
        ]
        check(ids, 403)
        q = q.where(plan.c.workspace_id.in_(ids), i.assignee_id != c.uid)
    return page(c.db, q)


@router.post(CARD + "/accept")
def accept(item_id: str, b: Version, p=P):
    row = activity_card(p, item_id, True)
    admin(p)
    check(
        not clean() or row.assignee_id != p.c.uid,
        403,
        "Собственный отчёт не принимается",
    )
    p.verify(row, b.version, ["kanban_stage"])
    check(row.kanban_stage == "acceptance", 422, "Карточка не на приёмке")
    result = apply_stage(p, row, "done", rework_flag=False, overdue=False)
    meta_update(p, row, accepted_at=now(), accepted_by=p.c.uid)
    notify(p, "accepted", [row.assignee_id])
    p.bump("card.accept", row.id)
    return result


def shift_plan(p, days):
    # All dated unfinished elements of this single plan, no fact/baseline mutation.
    for x in p.rows(item):
        try:
            values = shift_dates(x, days)
        except OverflowError:
            check(False, 422, "Дата вне допустимого диапазона")
        if values:
            p.update(item, x, x.version, values)


def block_session(p, row):
    key, at = uid(), now()
    p.db.execute(
        dilts_session.insert().values(
            id=key,
            tenant_id=p.c.tid,
            plan_id=p.p.id,
            item_id=row.id,
            attempt=count(p, dilts_session) + 1,
            created_at=at,
            deadline_at=at + 86400,
            created_by=p.c.uid,
        )
    )
    from .dilts_core import seed_roster

    ids = seed_roster(p.db, p.c.tid, p.p.id, key, at)
    if dilts_enabled():
        for aid in ids:
            events.send(
                p.db,
                p.c.tid,
                aid,
                "dilts_assigned",
                p.w.id,
                p.p.id,
                payload={"session_id": key},
            )
    return key


@router.post(CARD + "/reject")
def reject(item_id: str, b: Reject, p=P):
    row = activity_card(p, item_id, True)
    admin(p)
    check(
        not clean() or row.assignee_id != p.c.uid,
        403,
        "Собственный отчёт не принимается",
    )
    p.verify(row, b.version, ["kanban_stage"])
    check(row.kanban_stage == "acceptance", 422, "Карточка не на приёмке")
    blocked = row.rework_count >= 1
    key, at = uid(), now()
    p.db.execute(
        rework.insert().values(
            id=key,
            tenant_id=p.c.tid,
            plan_id=p.p.id,
            item_id=row.id,
            attempt=count(p, rework, row) + 1,
            rejected_by=p.c.uid,
            reason=b.reason,
            shift_days=b.shift_days,
            created_at=at,
            led_to_block=blocked,
        )
    )
    meta_update(p, row, last_rejected_at=at, last_rejected_by=p.c.uid)
    if blocked:
        # Keep the stage at acceptance until the whole plan is unblocked.
        p.update(
            item,
            row,
            row.version,
            dict(rework_flag=True, rework_count=row.rework_count + 1),
        )
        p.update(plan, p.p, p.p.version, dict(status="blocked"))
        sid = block_session(p, row)
        notify(p, "plan_blocked", team(p))
        p.bump(
            "card.reject",
            row.id,
            rework_id=key,
            shift_days=b.shift_days,
            reason=b.reason,
            led_to_block=blocked,
        )
        p.c.log("plan.block", p.p.id, item_id=row.id, session_id=sid)
        return dict(blocked=True, plan_id=p.p.id, version=p.p.version + 1)
    apply_stage(
        p,
        row,
        "implementation",
        rework_flag=True,
        rework_count=row.rework_count + 1,
        overdue=False,
    )
    shift_plan(p, b.shift_days)
    notify(p, "rejected_rework", team(p))
    p.bump(
        "card.reject",
        row.id,
        rework_id=key,
        shift_days=b.shift_days,
        reason=b.reason,
        led_to_block=blocked,
    )
    return dict(blocked=False, card=p.public(p.get(item, row.id)))


@router.get(BASE + "/reworks")
def reworks(p=P, page=Page):
    enabled(p)

    def redact(r):
        out = dict(r)
        if "members:read" not in p.rights:
            out.pop("rejected_by", None)
        return out

    return page(
        p.db,
        scoped(p, rework).order_by(
            rework.c.created_at.desc(), rework.c.attempt.desc(), rework.c.id
        ),
        redact,
    )


def current_session(p):
    x = (
        p.db.execute(
            scoped(p, dilts_session)
            .where(dilts_session.c.closed_at.is_(None))
            .order_by(dilts_session.c.attempt.desc())
        )
        .mappings()
        .first()
    )
    check(x, 404)
    return x


def dilts_enabled():
    return os.getenv("FEATURE_DILTS", "true").lower() != "false"


@router.get(BASE + "/block")
def block(plan_id: str, c=Auth):
    p = Plan.for_block(plan_id, c)
    session = current_session(p)
    last = (
        p.db.execute(
            scoped(p, rework)
            .where(rework.c.item_id == session.item_id, rework.c.led_to_block.is_(True))
            .order_by(rework.c.attempt.desc())
        )
        .mappings()
        .first()
    )
    return dict(
        plan_id=p.p.id,
        version=p.p.version,
        revision=p.p.revision,
        session_id=session.id,
        deadline_at=session.deadline_at,
        attempt=session.attempt,
        session_version=session.version,
        solved=session.solved_at is not None,
        reason=last.reason,
        shift_days=last.shift_days,
        force_available=not dilts_enabled()
        and p.w.status == "active"
        and not c.s.impersonated,
        feature_dilts=dilts_enabled(),
    )


@router.post(BASE + "/unblock")
def unblock(plan_id: str, b: Unblock, c=Auth):
    p = Plan.for_block(plan_id, c)
    check(p.w.status == "active")
    check(p.p.version == b.version, 409, "Версия плана изменилась")
    s = current_session(p)
    if dilts_enabled():
        check(not b.force, 422, "Force запрещён в MVP-4 [A17]")
        check(s.solved_at is not None, 422, "Сессия ещё не решена [D89]")
        check(
            b.session_id == s.id and b.session_version == s.version,
            409,
            "Сессия изменилась",
        )
    else:
        check(b.force, 422, "Требуется force в MVP-3 [A17]")
    row = p.get(item, s.item_id)
    apply_stage(
        p, row, "implementation", rework_flag=True, rework_count=0, overdue=False
    )
    shift_plan(p, b.shift_days)
    p.update(plan, p.p, p.p.version, dict(status="active"))
    c.db.execute(
        dilts_session.update()
        .where(
            dilts_session.c.tenant_id == c.tid,
            dilts_session.c.plan_id == p.p.id,
            dilts_session.c.id == s.id,
            dilts_session.c.closed_at.is_(None),
        )
        .values(
            closed_at=now(), unblocked_by=c.uid, version=dilts_session.c.version + 1
        )
    )
    notify(p, "plan_unblocked", team(p))
    p.bump("plan.unblock", p.p.id)
    # Force is explicit, audited; no fake solved_at.
    c.log(
        "plan.unblock.forced" if b.force else "dilts.unblock",
        p.p.id,
        reason=b.reason,
        shift_days=b.shift_days,
        session_id=s.id,
        force=b.force,
    )
    return dict(
        plan_id=p.p.id,
        status="active",
        version=p.p.version + 1,
        card=p.public(p.get(item, row.id)),
    )

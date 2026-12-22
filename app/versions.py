"""Immutable planning snapshots (§7). Never return raw snapshot rows to clients."""

from copy import deepcopy
from time import time_ns

from fastapi import APIRouter
from pydantic import PositiveInt
from sqlalchemy import select

from . import events
from .access import Page, check, now, one
from .domain import COST, PARENT, activity_budget, amount
from .orgs import Name, Version
from .plans import P
from .schema_001 import account, uid
from .schema_004 import version as versions
from .schema_005 import cover, dep, issue, plan
from .schema_010 import item

router = APIRouter(tags=["И4 · Версии"])
ITEM_FIELDS = (
    "id",
    "kind",
    "name",
    "parent_id",
    "slot",
    "milestone_type",
    "status",
    "reason",
    "assignee_id",
    "start",
    "end",
    "fact_start",
    "fact_end",
    "purchases",
    "cost_plan",
    "cost_fact",
    "cost_type",
    "recurrence_period",
    "recurrence_count",
)
ISSUE_FIELDS = ("id", "name", "severity", "owner_id", "status")


def pick(row, fields):
    return {k: row[k] for k in fields}


def capture(p):
    return dict(
        schema_version=2,
        plan=pick(p.p, ("name", "goal")),
        items=[pick(x, ITEM_FIELDS) for x in p.rows(item)],
        issues=[pick(x, ISSUE_FIELDS) for x in p.rows(issue)],
        dependencies=[pick(x, ("depends_on_id", "item_id")) for x in p.rows(dep)],
        coverage=[pick(x, ("milestone_id", "issue_id")) for x in p.rows(cover)],
    )


def redact(s, money):
    s = deepcopy(s)
    if not money:
        for row in s["items"]:
            for f in COST:
                row.pop(f, None)
    return s


class Stamp(Version):
    revision: PositiveInt


class Save(Stamp):
    name: Name


def authorize(p):
    p.write("members")  # confirmed manager/admin/operator
    check("budget:write" in p.rights)


def stamp(p, b):
    p.verify(p.p, b.version, ["name", "goal"])
    check(
        p.p.revision == b.revision,
        409,
        "План изменён",
        dict(
            current=p.public(p.p),
            conflicts=["revision"],
            author=(
                one(p.db, account, id=p.p.author_id) or {"display_name": "Планировщик"}
            )["display_name"],
        ),
    )


def ver(p, id):
    row = one(p.db, versions, tenant_id=p.c.tid, plan_id=p.p.id, id=id)
    check(row, 404)
    return row


def version_meta(v):
    return {
        k: v[k]
        for k in (
            "id",
            "name",
            "is_baseline",
            "created_at",
            "created_by",
            "approved_at",
            "restored_from",
        )
    }


def save(p, name, baseline=False, source=None):
    key = uid()
    p.db.execute(
        versions.insert().values(
            id=key,
            tenant_id=p.c.tid,
            plan_id=p.p.id,
            name=name,
            snapshot_json=capture(p),
            is_baseline=baseline,
            created_at=time_ns(),
            created_by=p.c.uid,
            approved_at=now() if baseline else None,
            approved_by=p.c.uid if baseline else None,
            restored_from=source,
        )
    )
    return version_meta(ver(p, key))


@router.get("/plans/{plan_id}/versions")
def listing(p=P, page=Page):
    q = (
        select(versions)
        .where(versions.c.tenant_id == p.c.tid, versions.c.plan_id == p.p.id)
        .order_by(versions.c.created_at.desc())
    )
    return page(p.db, q, version_meta)


@router.post("/plans/{plan_id}/versions")
def create(b: Save, p=P):
    authorize(p)
    stamp(p, b)
    out = save(p, b.name)
    p.c.log("version.create", p.p.id, version_id=out["id"])
    return out


@router.get("/plans/{plan_id}/versions/diff")
def diff(left: str, right: str, p=P):
    a, b = [redact(ver(p, k).snapshot_json, p.money) for k in (left, right)]
    changes = []
    for kind in ("plan", "items", "issues", "dependencies", "coverage"):

        def entries(s):
            if kind == "plan":
                return {"plan": s["plan"]}
            if kind == "dependencies":
                return {(r["depends_on_id"] + "→" + r["item_id"]): r for r in s[kind]}
            if kind == "coverage":
                return {(r["milestone_id"] + "→" + r["issue_id"]): r for r in s[kind]}
            return {r["id"]: r for r in s[kind]}

        x, y = entries(a), entries(b)
        for key in sorted(x.keys() | y.keys()):
            old, new = x.get(key, {}), y.get(key, {})
            fields = {
                k: dict(before=old.get(k), after=new.get(k))
                for k in old.keys() | new.keys()
                if old.get(k) != new.get(k)
            }
            if fields:
                changes.append(dict(kind=kind, entity_id=key, fields=fields))
    return dict(changes=changes)


@router.get("/plans/{plan_id}/versions/{version_id}")
def get(version_id: str, p=P):
    v = ver(p, version_id)
    return dict(**version_meta(v), snapshot=redact(v.snapshot_json, p.money))


@router.post("/plans/{plan_id}/approve")
def approve(b: Save, p=P):
    authorize(p)
    check("baseline" in p.rights)
    stamp(p, b)
    out = save(p, b.name, True)
    p.update(plan, p.p, b.version, dict(active_version_id=out["id"]))
    p.bump("plan.approve", p.p.id)
    return out


def current_baseline(p):
    if not p.p.active_version_id:
        return None
    return redact(ver(p, p.p.active_version_id).snapshot_json, p.money)


def restore(p, s):
    s = deepcopy(s)
    for row in s["items"]:
        row.setdefault("purchases", None)
    from .harada_acl import clean

    if clean():
        check(
            not activity_budget(s["items"])["legacy"],
            409,
            "Снимок содержит старые сметы вне мероприятий; восстановление нарушит перенос сметы",
        )
        # A snapshot must never create, delete or rename map-bound entities.
        live = p.nodes()
        fields = ("id", "kind", "name", "parent_id", "slot", "start", "end")
        current = {
            r.id: tuple(r[k] for k in fields)
            for r in live.values()
            if r.kind in ("subgoal", "task")
        }
        target = {
            r["id"]: tuple(r[k] for k in fields)
            for r in s["items"]
            if r["kind"] in ("subgoal", "task")
        }
        check(
            current == target and s["plan"] == {"name": p.p.name, "goal": p.p.goal},
            409,
            "Откат затрагивает карту; сначала согласуйте её изменение",
        )
    # Every referenced participant must still be eligible in this workspace.
    for row in s["items"]:
        p.eligible(row["assignee_id"])
    for row in s["issues"]:
        p.eligible(row["owner_id"])
    if p.p.kanban_enabled:
        from .execution import has_history

        live = p.nodes()
        target_ids = {r["id"] for r in s["items"]}
        for row in live.values():
            if row.kind == "activity" and row.id not in target_ids:
                check(
                    not has_history(p, row),
                    422,
                    "Откат удаляет карточку с историей исполнения",
                )
        # Preserve stage, status, fact and counters for live activities; a restored deleted
        # activity may be planned only, never resurrect previously executed work.
        s = deepcopy(s)
        for row in s["items"]:
            if row["kind"] != "activity":
                continue
            current = live.get(row["id"])
            if current:
                for k in (
                    "status",
                    "reason",
                    "fact_start",
                    "fact_end",
                    "kanban_stage",
                    "rework_count",
                    "rework_flag",
                    "overdue",
                ):
                    row[k] = current[k]
                if current.kanban_stage not in ("planned", "done"):
                    check(
                        row["start"] and row["end"],
                        422,
                        "Откат убирает даты начатого мероприятия",
                    )
            else:
                old = one(p.db, item, tenant_id=p.c.tid, plan_id=p.p.id, id=row["id"])
                check(
                    old and not has_history(p, old),
                    422,
                    "Откат восстанавливает карточку с историей исполнения",
                )
                row.update(
                    status="not_started",
                    reason=None,
                    kanban_stage="planned",
                    rework_count=0,
                    rework_flag=False,
                    overdue=False,
                )
    for t in (dep, cover, item, issue):
        p.retire(t, t.c.id != None)
    for t, rows in (
        (item, sorted(s["items"], key=lambda x: list(PARENT).index(x["kind"]))),
        (issue, s["issues"]),
    ):
        for row in rows:
            old = one(p.db, t, tenant_id=p.c.tid, plan_id=p.p.id, id=row["id"])
            check(old, 409, "История сущности недоступна")
            p.db.execute(
                t.update()
                .where(
                    t.c.tenant_id == p.c.tid, t.c.plan_id == p.p.id, t.c.id == row["id"]
                )
                .values(
                    **{k: v for k, v in row.items() if k != "id"},
                    deleted_at=None,
                    author_id=p.c.uid,
                    version=t.c.version + 1,
                )
            )
    for t, k in ((dep, "dependencies"), (cover, "coverage")):
        for row in s[k]:
            p.insert(t, **row)
    p.update(plan, p.p, p.p.version, s["plan"])
    p.bump("plan.rollback", p.p.id)
    p.p = one(p.db, plan, tenant_id=p.c.tid, id=p.p.id)


@router.post("/plans/{plan_id}/versions/{version_id}/rollback")
def rollback(version_id: str, b: Save, p=P):
    authorize(p)
    stamp(p, b)
    row = ver(p, version_id)
    save(p, "Перед откатом · " + b.name)
    restore(p, row.snapshot_json)
    out = save(p, b.name, source=version_id)
    events.journal(p.c, p.w.id, p.p.id, "rollback", "plan", p.p.id)
    return out


def baseline_fields(p, response):
    s = current_baseline(p)
    if not s:
        return response
    by_id = {x["id"]: x for x in s["items"]}
    for x in response["items"]:
        old = by_id.get(x["id"])
        if old:
            x["baseline"] = {k: old[k] for k in ("start", "end")}
            from datetime import date

            x["delta_days"] = {
                k: (date.fromisoformat(x[k]) - date.fromisoformat(old[k])).days
                if x[k] and old[k]
                else None
                for k in ("start", "end")
            }
    return response


def budget_baseline(p, out):
    s = current_baseline(p)
    if s:
        # Baseline was approved with its then-current cost model. After 011, live
        # budget is normalized, while historical approved totals stay identical.
        out["baseline"] = sum(amount(x, "cost_plan") for x in s["items"])
        out["delta"] = out["actual"] - out["baseline"]
    return out

"""Plan portability and imports, D24/D49/C5. Validate complete graph before writes."""

from time import time_ns
from typing import Literal

from fastapi import APIRouter
from sqlalchemy import select

from . import events
from .access import Auth, check, one
from .contracts import NewIssue, NewItem
from .domain import PARENT, graph, health
from .orgs import Body, Name, Version
from .plans import P, Plan
from .schema_001 import account, member, uid
from .schema_003 import activity, attachment, comment, notice
from .schema_004 import import_job
from .schema_005 import cover, dep, issue, plan
from .schema_010 import item
from .versions import Stamp, capture

router = APIRouter(tags=["И4 · Импорт и перенос"])


class ImportedItem(NewItem):
    id: Name
    status: Literal["not_started", "in_progress", "blocked", "done"] = "not_started"
    reason: str | None = None
    assignee_name: str | None = None


class ImportedIssue(NewIssue):
    id: Name
    status: Literal["open", "resolved"] = "open"
    owner_name: str | None = None


class ImportedPlan(Body):
    name: Name
    goal: str = ""


class Edge(Body):
    item_id: Name
    depends_on_id: Name


class Cover(Body):
    milestone_id: Name
    issue_id: Name


class Document(Body):
    schema_version: Literal[2]
    plan: ImportedPlan
    items: list[ImportedItem]
    issues: list[ImportedIssue]
    dependencies: list[Edge]
    coverage: list[Cover]


class Import(Body):
    workspace_id: Name
    document: Document


class Resolve(Version):
    assignments: dict[str, Name | None]


class Move(Stamp):
    workspace_id: Name


def check_capacity(c, w):
    if w.type == "team":
        return
    q = select(plan.c.id).where(plan.c.tenant_id == c.tid, plan.c.workspace_id == w.id)
    if w.type == "project":
        q = q.where(plan.c.status != "archived")
    check(not c.db.scalar(q.limit(1)), 409, "В пространстве уже есть план")


def dest(c, id):
    w = c.workspace(id, "members:write", True)
    check("budget:write" in c.rights(w))
    check_capacity(c, w)
    return w


def validate(s):
    nodes = {r["id"]: r for r in s["items"]}
    issues = {r["id"]: r for r in s["issues"]}
    check(
        len(nodes) == len(s["items"]) and len(issues) == len(s["issues"]),
        422,
        "Повтор ID",
    )
    slots = set()
    for r in nodes.values():
        kind = r["kind"]
        parent = nodes.get(r["parent_id"])
        check(
            (kind == "subgoal" and r["parent_id"] is None)
            or (parent and PARENT[kind] == parent["kind"]),
            422,
            "Нарушена иерархия",
        )
        if kind in ("subgoal", "task"):
            key = (r["parent_id"], r["slot"])
            check(
                r["slot"] is not None and key not in slots,
                422,
                "Лимит 8×8 или занятая ячейка",
            )
            slots.add(key)
        else:
            check(r["slot"] is None, 422)
        check((kind == "milestone") == bool(r["milestone_type"]), 422, "Тип вехи")
        check(r["status"] != "blocked" or r["reason"], 422, "Нет причины блокировки")
        for a, b in [("start", "end"), ("fact_start", "fact_end")]:
            check(not r[a] or not r[b] or r[a] <= r[b], 422, "Битые даты")
        check(
            r["cost_plan"] is not None
            and r["cost_fact"] is not None
            and r["cost_type"] is not None,
            422,
            "Некорректная смета",
        )
        check(
            all(
                bool(r[k]) == (r["cost_type"] == "recurring")
                for k in ("recurrence_period", "recurrence_count")
            ),
            422,
            "Некорректная периодичность",
        )
    edges = [(r["depends_on_id"], r["item_id"]) for r in s["dependencies"]]
    check(
        len(set(edges)) == len(edges)
        and all(a in nodes and b in nodes for a, b in edges),
        422,
        "Битая зависимость",
    )
    try:
        graph(nodes, edges)
    except ValueError as ex:
        check(False, 422, str(ex))
    links = [(r["milestone_id"], r["issue_id"]) for r in s["coverage"]]
    check(
        len(set(links)) == len(links)
        and all(
            a in nodes and nodes[a]["kind"] == "milestone" and b in issues
            for a, b in links
        ),
        422,
        "Битое покрытие",
    )
    return health(nodes, edges, issues.values(), s["coverage"])


def normalized(doc):
    s = doc.model_dump()
    for row, raw in zip(s["items"], doc.items):
        for k, v in [("cost_plan", 0), ("cost_fact", 0), ("cost_type", "one_time")]:
            if k not in raw.model_fields_set:
                row[k] = v
        if row.get("purchases") is not None:
            for entry in row["purchases"]:
                entry["name"] = entry["name"].strip()
                check(entry["name"], 422, "Укажите название закупки")
            total = sum(entry["amount"] for entry in row["purchases"])
            check(total <= 2**63 - 1, 422)
            check(
                "cost_plan" not in raw.model_fields_set or row["cost_plan"] == total,
                422,
            )
            row["cost_plan"] = total
    return s


def eligible(c, wid, aid):
    return bool(
        not aid
        or one(c.db, member, tenant_id=c.tid, workspace_id=wid, account_id=aid)
        and one(c.db, member, tenant_id=c.tid, workspace_id=wid, account_id=aid).ws_role
        != "ws_guest"
    )


def clone(c, w, s, source=None, resolve=False):
    names = {}
    for a in c.db.execute(
        select(account.c.id, account.c.display_name)
        .join(member, member.c.account_id == account.c.id)
        .where(
            member.c.tenant_id == c.tid,
            member.c.workspace_id == w.id,
            member.c.ws_role != "ws_guest",
            account.c.status == "active",
        )
    ).mappings():
        names.setdefault(a.display_name, []).append(a.id)
    key = uid()
    c.db.execute(
        plan.insert().values(
            id=key, tenant_id=c.tid, workspace_id=w.id, author_id=c.uid, **s["plan"]
        )
    )
    mapping = {r["id"]: uid() for r in s["items"]}
    riskmap = {r["id"]: uid() for r in s["issues"]}
    pending = []
    for table, rows, ids, field, nfield in (
        (
            item,
            sorted(s["items"], key=lambda x: list(PARENT).index(x["kind"])),
            mapping,
            "assignee_id",
            "assignee_name",
        ),
        (issue, s["issues"], riskmap, "owner_id", "owner_name"),
    ):
        for original in rows:
            r = dict(original)
            old = r.pop("id")
            r.pop(nfield, None)
            if resolve:
                value = original.get(nfield)
                matches = names.get(value, [])
                r[field] = matches[0] if len(matches) == 1 else None
                if (value or original.get(field)) and not r[field]:
                    pending.append(
                        dict(
                            id=ids[old],
                            kind=table.name,
                            field=field,
                            name=value,
                            reason="ambiguous" if len(matches) > 1 else "missing",
                        )
                    )
            else:
                check(
                    eligible(c, w.id, r[field]),
                    422,
                    "Назначение отсутствует в целевом пространстве",
                )
            if table is item:
                r["parent_id"] = mapping.get(r["parent_id"])
            c.db.execute(
                table.insert().values(
                    id=ids[old], tenant_id=c.tid, plan_id=key, author_id=c.uid, **r
                )
            )
    for table, rows, fields, maps in (
        (dep, s["dependencies"], ("depends_on_id", "item_id"), (mapping, mapping)),
        (cover, s["coverage"], ("milestone_id", "issue_id"), (mapping, riskmap)),
    ):
        for r in rows:
            c.db.execute(
                table.insert().values(
                    tenant_id=c.tid,
                    plan_id=key,
                    author_id=c.uid,
                    **{f: m[r[f]] for f, m in zip(fields, maps)},
                )
            )
    c.log("plan.import" if resolve else "plan.copy", key, source=source)
    events.journal(c, w.id, key, "import" if resolve else "copy", "plan", key)
    return key, pending


@router.post("/import")
def import_data(b: Import, c=Auth):
    w = dest(c, b.workspace_id)
    s = normalized(b.document)
    warnings = validate(s)
    key, pending = clone(c, w, s, resolve=True)
    jid = uid()
    report = dict(pending=pending, warnings=warnings, migrations=[])
    c.db.execute(
        import_job.insert().values(
            id=jid,
            tenant_id=c.tid,
            plan_id=key,
            actor_id=c.uid,
            report=report,
            created_at=time_ns(),
        )
    )
    return dict(id=jid, plan_id=key, report=report, version=1)


@router.post("/import/{id}/resolve")
def resolve(id: str, b: Resolve, c=Auth):
    c.scope()
    j = one(c.db, import_job, tenant_id=c.tid, id=id)
    check(j, 404)
    p = Plan(j.plan_id, c)
    p.write("members")
    c.verify_version(j, b.version, ["report"])
    pending = {r["id"]: r for r in j.report["pending"]}
    check(b.assignments.keys() <= pending.keys(), 422)
    for key, aid in b.assignments.items():
        p.eligible(aid)
        entry = pending[key]
        t = item if entry["kind"] == "plan_item" else issue
        x = p.get(t, key)
        p.update(t, x, x.version, {entry["field"]: aid})
    report = dict(
        j.report,
        pending=[r for r in j.report["pending"] if r["id"] not in b.assignments],
    )
    c.update(import_job, j, b.version, report=report)
    p.bump("import.resolve", p.p.id)
    return dict(report=report, version=b.version + 1)


@router.post("/plans/{plan_id}/copy")
def copy_plan(b: Move, p=P):
    from .versions import authorize, stamp

    authorize(p)
    stamp(p, b)
    w = dest(p.c, b.workspace_id)
    key, _ = clone(p.c, w, capture(p), source=p.p.id)
    return {"id": key}


@router.post("/plans/{plan_id}/move")
def move(b: Move, p=P):
    from .versions import authorize, stamp

    authorize(p)
    stamp(p, b)
    w = dest(p.c, b.workspace_id)
    check(w.id != p.w.id, 422)
    for row in p.rows(item):
        check(
            eligible(p.c, w.id, row.assignee_id),
            422,
            "Исполнитель отсутствует в целевом пространстве",
        )
    for row in p.rows(issue):
        check(
            eligible(p.c, w.id, row.owner_id),
            422,
            "Владелец риска отсутствует в целевом пространстве",
        )
    for t in (attachment,):
        ids = select(comment.c.id).where(
            comment.c.tenant_id == p.c.tid, comment.c.plan_id == p.p.id
        )
        p.db.execute(
            t.update()
            .where(t.c.tenant_id == p.c.tid, t.c.comment_id.in_(ids))
            .values(workspace_id=w.id)
        )
    for t in (comment, activity, notice):
        p.db.execute(
            t.update()
            .where(t.c.tenant_id == p.c.tid, t.c.plan_id == p.p.id)
            .values(workspace_id=w.id)
        )
    p.update(plan, p.p, b.version, dict(workspace_id=w.id))
    p.c.log("plan.move", p.p.id, source=p.w.id, destination=w.id)
    events.journal(p.c, w.id, p.p.id, "move", "plan", p.p.id)
    return {"id": p.p.id, "workspace_id": w.id}

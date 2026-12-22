"""Harada foundation, an opt-in parallel workspace; not the legacy ACL cutover."""

import os
import re
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, model_validator
from sqlalchemy import select

from . import harada_execution as he
from .access import Auth, check, now, one
from .domain import activity_budget
from .harada_acl import clean
from .schema_001 import account, org, uid, ws
from .schema_005 import plan
from .schema_008 import binding, grant, node, relation, task_binding
from .schema_010 import item

router = APIRouter(tags=["Харада · фундамент"])
STATUS = Literal[
    "кандидат", "в плане", "в работе", "готово", "на 2028", "нужно решение"
]
ROLE = Literal["chief", "direction_lead", "project_lead", "project_member"]
SECTION = Literal["structure", "gantt", "issues", "budget", "report"]
LEVEL = {"chief": 0, "direction_lead": 1, "project_lead": 2, "project_member": 2}
Title = Annotated[str, Field(min_length=1, max_length=300)]
Description = Annotated[str, Field(max_length=12000)]
Slot = Annotated[int, Field(ge=1, le=1000000)]
Year = Annotated[int, Field(ge=1900, le=9999)]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Fields(Body):
    title: Title
    description: Description = ""
    responsible: Annotated[str, Field(max_length=300)] = ""
    start: date | None = None
    end: date | None = None
    map_status: STATUS | None = None
    notes: Description = ""

    @model_validator(mode="after")
    def period(self):
        if self.start and self.end and self.start > self.end:
            raise ValueError("Начало позже окончания")
        return self


class Root(Fields):
    year: Year


class Child(Fields):
    parent_id: str
    parent_version: PositiveInt
    slot: Slot


class Update(Fields):
    version: PositiveInt


class V(Body):
    version: PositiveInt


class Swap(Body):
    first_id: str
    second_id: str
    first_version: PositiveInt
    second_version: PositiveInt


class Grant(Body):
    account_id: str
    node_id: str
    role: ROLE
    sections: list[SECTION] = Field(default_factory=list)


class Relation(Body):
    target_id: str
    kind: Literal["result", "related", "same"]


class Relations(V):
    anchor_id: str
    relations: list[Relation] = Field(max_length=1000)


class LinkPlan(V):
    plan_id: str
    tasks: dict[str, str]


class RefFields(Body):
    t: Title
    d: Description = ""
    o: Annotated[str, Field(max_length=300)] = ""
    s: date | None = None
    e: date | None = None
    st: STATUS | None = None
    l: Annotated[str, Field(max_length=1000)] = ""
    n: Description = ""

    @model_validator(mode="after")
    def period(self):
        if self.s and self.e and self.s > self.e:
            raise ValueError("Начало позже окончания")
        return self

    def fields(self):
        return Fields(
            title=self.t,
            description=self.d,
            responsible=self.o,
            start=self.s,
            end=self.e,
            map_status=self.st,
            notes=self.n,
        )


class Reference(Body):
    kind: Literal["harada-plan"]
    v: int
    year: Year
    root: RefFields
    nodes: dict[str, RefFields] = Field(max_length=20000)
    inbox: list[str] = Field(default_factory=list, max_length=1000)
    ref: list[tuple[str, str]] = Field(default_factory=list, max_length=1000)
    people: list[tuple[str, str]] = Field(default_factory=list, max_length=1000)
    exported: str | None = None


def enabled():
    return clean() or os.getenv("FEATURE_HARADA_PREVIEW", "false").lower() == "true"


def feature(c):
    check(enabled(), 404)
    c.scope()
    check(not c.s.impersonated, 403)


def bump(c, row, version, **changes):
    check(row.version == version, 409, "Версия карты изменилась")
    n = c.db.execute(
        node.update()
        .where(
            node.c.tenant_id == c.tid,
            node.c.id == row.id,
            node.c.version == version,
            node.c.deleted_at.is_(None),
        )
        .values(**changes, version=version + 1)
    ).rowcount
    check(n == 1, 409)


class Scope:
    def __init__(self, c):
        feature(c)
        self.c = c
        self.rows = {
            r.id: r
            for r in c.db.execute(
                select(node).where(
                    node.c.tenant_id == c.tid, node.c.deleted_at.is_(None)
                )
            ).mappings()
        }
        self.grants = (
            list(
                c.db.execute(
                    select(grant).where(
                        grant.c.tenant_id == c.tid,
                        grant.c.account_id == c.uid,
                        grant.c.revoked_at.is_(None),
                    )
                ).mappings()
            )
            if not c.op
            else []
        )
        self.grants = [g for g in self.grants if g.node_id in self.rows]
        self.blocked = (
            set(
                c.db.scalars(
                    select(binding.c.node_id)
                    .join(
                        plan,
                        (binding.c.tenant_id == plan.c.tenant_id)
                        & (binding.c.plan_id == plan.c.id),
                    )
                    .where(binding.c.tenant_id == c.tid, plan.c.status == "blocked")
                )
            )
            if clean()
            else set()
        )

    def locked(self, id):
        return bool(self.blocked.intersection(self.ancestors(id)))

    def ancestors(self, id):
        ids = []
        while id in self.rows and id not in ids:
            ids.append(id)
            id = self.rows[id].parent_id
        return ids

    def allows(self, id, write=False, section=None):
        if id not in self.rows:
            return False
        if self.c.op:
            return True
        lineage = self.ancestors(id)
        for g in self.grants:
            if g.node_id not in lineage:
                continue
            if not write or g.role != "project_member":
                return True
            if self.rows[id].level == 3 and (
                section in g.sections
                if section
                else bool(set(g.sections) & {"structure", "gantt"})
            ):
                return True
        return False

    def get(self, id, write=False):
        check(self.allows(id), 404)
        check(not write or self.allows(id, True), 403)
        check(
            not self.locked(id) or (not write and id in self.blocked),
            423,
            "План заблокирован",
        )
        return self.rows[id]

    def anchors(self):
        ids = (
            set(r.id for r in self.rows.values() if r.level == 0)
            if self.c.op
            else {g.node_id for g in self.grants}
        )
        return sorted(
            (self.rows[id] for id in ids if not (set(self.ancestors(id)[1:]) & ids)),
            key=lambda r: (r.year or 0, r.title, r.id),
        )

    def descendants(self, id):
        return [r for r in self.rows.values() if id in self.ancestors(r.id)]

    def public(self, row, anchor):
        chain = self.ancestors(row.id)
        code = (
            ".".join(
                str(self.rows[k].slot)
                for k in reversed(chain[: chain.index(anchor) + 1])
                if self.rows[k].slot is not None
            )
            or "0"
        )
        blocked = row.id in self.blocked
        return dict(
            id=row.id,
            blocked=blocked,
            version=row.version,
            level=row.level,
            parent_id=None if row.id == anchor else row.parent_id,
            slot=row.slot,
            year=row.year,
            code=code,
            title="План заблокирован" if blocked else row.title,
            description="" if blocked else row.description,
            responsible="" if blocked else row.responsible,
            start=None if blocked else row.start,
            end=None if blocked else row.end,
            map_status=None if blocked else row.map_status,
            notes="" if blocked else row.notes,
            extras=row.extras if row.level == 0 else {},
            writable=not blocked and self.allows(row.id, True),
            edit_sections=[
                k
                for k in ("structure", "gantt")
                if not blocked and self.allows(row.id, True, k)
            ],
        )

    def map_budget(self, rows):
        """Sum only readable, unlocked project budgets inside the requested branch."""
        visible = {r.id for r in rows}
        totals = {}

        def add(id, planned, actual):
            entry = totals.setdefault(id, {"planned": 0, "actual": 0, "projects": 0})
            entry["planned"] += planned
            entry["actual"] += actual
            entry["projects"] += 1

        for r in rows:
            if r.level != 2 or self.locked(r.id) or not self.allows(r.id):
                continue
            b = one(self.c.db, binding, tenant_id=self.c.tid, node_id=r.id)
            if not b:
                continue
            p = one(self.c.db, plan, tenant_id=self.c.tid, id=b.plan_id)
            if not p or p.status == "blocked":
                continue
            w = one(self.c.db, ws, tenant_id=self.c.tid, id=p.workspace_id)
            if not w or "budget:read" not in self.c.rights(w):
                continue
            items = (
                self.c.db.execute(
                    select(item).where(
                        item.c.tenant_id == self.c.tid,
                        item.c.plan_id == p.id,
                        item.c.deleted_at.is_(None),
                    )
                )
                .mappings()
                .all()
            )
            sums = activity_budget(items)
            for ancestor in self.ancestors(r.id):
                if ancestor in visible:
                    add(ancestor, sums["planned"], sums["actual"])
            for link in self.c.db.execute(
                select(task_binding).where(
                    task_binding.c.tenant_id == self.c.tid,
                    task_binding.c.plan_id == p.id,
                )
            ).mappings():
                if link.node_id in visible and link.item_id in sums["items"]:
                    x = sums["items"][link.item_id]
                    add(link.node_id, x["planned"], x["actual"])
        return totals

    def tree(self, anchor):
        # One response is confined to a chosen starting branch, even for grants in several branches.
        self.get(anchor)
        check(anchor in {r.id for r in self.anchors()}, 404)
        rows = [
            r
            for r in self.descendants(anchor)
            if not self.locked(r.id) or r.id in self.blocked
        ]
        ids = {r.id for r in rows if r.id not in self.blocked}
        links = [
            dict(source_id=r.source_id, target_id=r.target_id, kind=r.kind)
            for r in self.c.db.execute(
                select(relation).where(
                    relation.c.tenant_id == self.c.tid,
                    relation.c.source_id.in_(ids),
                    relation.c.target_id.in_(ids),
                )
            ).mappings()
        ]
        result = [self.public(r, anchor) for r in rows]
        if clean():
            budgets = self.map_budget(rows)
            for r in result:
                if r["id"] in budgets:
                    r["budget"] = budgets[r["id"]]
        return dict(anchor=anchor, nodes=result, relations=links)


@router.get("/harada/status")
def status(c=Auth):
    if not enabled() or not c.tid:
        return {"enabled": False}
    c.scope()
    return {
        "enabled": not bool(c.s.impersonated),
        "preview": not clean(),
        "clean": clean(),
    }


@router.get("/harada/anchors")
def anchors(c=Auth):
    s = Scope(c)
    return {"items": [s.public(x, x.id) for x in s.anchors()], "operator": bool(c.op)}


@router.get("/harada/tree/{id}")
def tree(id: str, c=Auth):
    return Scope(c).tree(id)


def new_root(c, b, extras=None):
    check(
        not one(c.db, node, tenant_id=c.tid, year=b.year, level=0, deleted_at=None),
        409,
        "Карта года уже существует",
    )
    id = uid()
    c.db.execute(
        node.insert().values(
            id=id,
            tenant_id=c.tid,
            level=0,
            **b.model_dump(mode="json"),
            extras=extras or {},
        )
    )
    c.log("harada.root.create", id)
    return id


@router.post("/harada/roots", status_code=201)
def create_root(b: Root, c=Auth):
    feature(c)
    c.platform()
    return {"id": new_root(c, b)}


@router.post("/harada/nodes", status_code=201)
def create_node(b: Child, c=Auth):
    s = Scope(c)
    parent = s.get(b.parent_id, True)
    check(parent.level < 3, 422, "У задачи нет дочерних квадратов")
    check(
        not one(
            c.db,
            node,
            tenant_id=c.tid,
            parent_id=parent.id,
            slot=b.slot,
            deleted_at=None,
        ),
        409,
        "Ячейка занята",
    )
    bump(c, parent, b.parent_version)
    id = uid()
    c.db.execute(
        node.insert().values(
            id=id,
            tenant_id=c.tid,
            level=parent.level + 1,
            **b.model_dump(mode="json", exclude={"parent_version"}),
        )
    )
    if clean():
        if parent.level == 1:
            he.project(c, id)
        elif parent.level == 2:
            he.task(c, id)
    c.log("harada.node.create", id)
    return {"id": id}


@router.patch("/harada/nodes/{id}")
def update_node(id: str, b: Update, c=Auth):
    s = Scope(c)
    row = s.get(id, True)
    changes = {
        k: v
        for k, v in b.model_dump(mode="json", exclude={"version"}).items()
        if row[k] != v
    }
    for key in changes:
        check(
            s.allows(id, True, "gantt" if key in ("start", "end") else "structure"), 403
        )
    bump(c, row, b.version, **changes)
    if clean():
        he.mirror_from_map(c, row, changes)
    c.log("harada.node.update", id)
    return {"id": id, "version": b.version + 1}


@router.post("/harada/swap")
def swap(b: Swap, c=Auth):
    s = Scope(c)
    a, z = s.get(b.first_id, True), s.get(b.second_id, True)
    check(a.id != z.id and a.level == z.level and a.level > 0, 422)
    check(s.ancestors(a.id)[-1] == s.ancestors(z.id)[-1], 422, "Разные карты")
    check(a.version == b.first_version and z.version == b.second_version, 409)
    # Only users who can also change both parents can move their slots across branches.
    ap, zp = s.get(a.parent_id, True), s.get(z.parent_id, True)
    check(
        not any(s.locked(r.id) for n in (a, z) for r in s.descendants(n.id)),
        423,
        "В ветви заблокированный проект",
    )
    # Explicitly linked tasks/projects must remain in their mapped execution context.
    check(
        not any(
            one(c.db, t, tenant_id=c.tid, node_id=r.id)
            for t in ((task_binding,) if clean() else (binding, task_binding))
            for r in (a, z)
        )
        or a.parent_id == z.parent_id,
        409,
        "Сначала согласуйте перенос исполнения",
    )
    temp = max((r.slot or 0 for r in s.rows.values()), default=0) + 1
    c.db.execute(
        node.update()
        .where(node.c.tenant_id == c.tid, node.c.id == a.id)
        .values(slot=temp)
    )
    bump(c, z, b.second_version, parent_id=a.parent_id, slot=a.slot)
    bump(c, a, b.first_version, parent_id=z.parent_id, slot=z.slot)
    for parent in {ap.id: ap, zp.id: zp}.values():
        bump(c, parent, parent.version)
    if clean():
        he.sync_all(c)
    c.log("harada.swap", a.id, other=z.id)
    return {"ok": True}


@router.post("/harada/nodes/{id}/clear")
def clear(id: str, b: V, c=Auth):
    s = Scope(c)
    row = s.get(id, True)
    check(row.level > 0, 422, "Корневая карта не очищается")
    branch = s.descendants(id)
    ids = {r.id for r in branch}
    check(all(s.allows(i, True) for i in ids), 403)
    if clean():
        he.clear_branch(c, ids)
    for t in () if clean() else (binding, task_binding):
        check(
            not c.db.scalar(
                select(t.c.id)
                .where(t.c.tenant_id == c.tid, t.c.node_id.in_(ids))
                .limit(1)
            ),
            409,
            "Ветвь связана с существующим исполнением",
        )
    parent = s.get(row.parent_id, True)
    bump(c, row, b.version, deleted_at=now())
    for r in branch:
        if r.id != row.id:
            bump(c, r, r.version, deleted_at=now())
    bump(c, parent, parent.version)
    c.log("harada.clear", id, count=len(ids))
    return {"cleared": len(ids)}


@router.put("/harada/nodes/{id}/relations")
def set_relations(id: str, b: Relations, c=Auth):
    s = Scope(c)
    row = s.get(id, True)
    check(s.allows(id, True, "structure"), 403)
    check(b.anchor_id in {r.id for r in s.anchors()}, 404)
    check(b.anchor_id in s.ancestors(id), 404)
    entries = {(r.target_id, r.kind) for r in b.relations}
    check(len(entries) == len(b.relations), 422)
    for target, _ in entries:
        s.get(target)
        check(target != id and b.anchor_id in s.ancestors(target), 422)
    # Preserve links outside the caller's visible scope.
    old = (
        c.db.execute(
            select(relation).where(
                relation.c.tenant_id == c.tid, relation.c.source_id == id
            )
        )
        .mappings()
        .all()
    )
    for r in old:
        if b.anchor_id in s.ancestors(r.target_id):
            c.db.execute(
                relation.delete().where(
                    relation.c.tenant_id == c.tid, relation.c.id == r.id
                )
            )
    for target, kind in entries:
        c.db.execute(
            relation.insert().values(
                tenant_id=c.tid, source_id=id, target_id=target, kind=kind
            )
        )
    bump(c, row, b.version)
    c.log("harada.relations", id)
    return {"version": b.version + 1}


@router.get("/harada/operator/members")
def members(c=Auth):
    feature(c)
    c.platform()
    return {
        "items": [
            dict(id=r.id, display_name=r.display_name)
            for r in c.db.execute(
                select(account.c.id, account.c.display_name)
                .join(org, org.c.account_id == account.c.id)
                .where(
                    org.c.tenant_id == c.tid,
                    org.c.status == "active",
                    account.c.status == "active",
                    account.c.operator.is_(False),
                )
                .order_by(account.c.display_name)
            ).mappings()
        ]
    }


@router.get("/harada/operator/grants")
def grants(c=Auth):
    feature(c)
    c.platform()
    return {
        "items": [
            dict(r)
            for r in c.db.execute(
                select(grant).where(
                    grant.c.tenant_id == c.tid, grant.c.revoked_at.is_(None)
                )
            ).mappings()
        ]
    }


@router.post("/harada/operator/grants", status_code=201)
def assign(b: Grant, c=Auth):
    s = Scope(c)
    c.platform()
    n = s.get(b.node_id)
    check(n.level == LEVEL[b.role], 422, "Роль не соответствует уровню")
    check(
        one(c.db, org, tenant_id=c.tid, account_id=b.account_id, status="active"), 404
    )
    a = one(c.db, account, id=b.account_id)
    check(a and a.status == "active" and not a.operator, 404)
    check(
        not one(
            c.db,
            grant,
            tenant_id=c.tid,
            account_id=b.account_id,
            node_id=n.id,
            role=b.role,
            revoked_at=None,
        ),
        409,
    )
    id = uid()
    c.db.execute(grant.insert().values(tenant_id=c.tid, id=id, **b.model_dump()))
    if clean():
        he.sync_all(c)
    c.log("harada.role.assign", id)
    return {"id": id, "version": 1}


@router.post("/harada/operator/grants/{id}/revoke")
def revoke(id: str, b: V, c=Auth):
    feature(c)
    c.platform()
    g = one(c.db, grant, tenant_id=c.tid, id=id, revoked_at=None)
    check(g, 404)
    check(g.version == b.version, 409)
    c.db.execute(
        grant.update()
        .where(
            grant.c.tenant_id == c.tid, grant.c.id == id, grant.c.version == b.version
        )
        .values(version=b.version + 1, revoked_at=now())
    )
    if clean():
        he.sync_all(c)
    c.log("harada.role.revoke", id)
    return {"revoked": True}


def numeric(code):
    return tuple(map(int, code.split(".")))


@router.post("/harada/import", status_code=201)
def import_map(b: Reference, c=Auth):
    feature(c)
    c.platform()
    codes = sorted(b.nodes, key=lambda x: (x.count("."), x))
    for code in codes:
        check(
            re.fullmatch(r"[1-9][0-9]{0,5}(?:\.[1-9][0-9]{0,5}){0,2}", code),
            422,
            "Некорректный код или уровень >3",
        )
        check("." not in code or code.rsplit(".", 1)[0] in b.nodes, 422, "Нет родителя")
        b.nodes[code].fields()
    links = []
    for code, n in b.nodes.items():
        if n.l:
            for symbol, target in re.findall(r"([→~=])\s*([0-9.]+)", n.l):
                check(
                    target in b.nodes and target != code, 422, "Не найдена цель связи"
                )
                links.append(
                    (code, target, {"→": "result", "~": "related", "=": "same"}[symbol])
                )
            check(
                re.sub(r"[→~=]\s*[0-9.]+[\s,;]*", "", n.l).strip() == "",
                422,
                "Неизвестный формат связи",
            )
    root = new_root(
        c,
        Root(year=b.year, **b.root.fields().model_dump()),
        {"inbox": b.inbox, "ref": b.ref, "people": b.people},
    )
    ids = {"": root}
    for code in sorted(codes, key=numeric):
        vals = numeric(code)
        id = ids[code] = uid()
        parent = code.rsplit(".", 1)[0] if "." in code else ""
        c.db.execute(
            node.insert().values(
                id=id,
                tenant_id=c.tid,
                level=len(vals),
                slot=vals[-1],
                parent_id=ids[parent],
                **b.nodes[code].fields().model_dump(mode="json"),
            )
        )
        if clean():
            if len(vals) == 2:
                he.project(c, id)
            elif len(vals) == 3:
                he.task(c, id)
    for source, target, kind in set(links):
        c.db.execute(
            relation.insert().values(
                tenant_id=c.tid, source_id=ids[source], target_id=ids[target], kind=kind
            )
        )
    c.log("harada.import", root, count=len(codes))
    return {"id": root, "count": len(codes)}


@router.get("/harada/export/{id}")
def export_map(id: str, c=Auth):
    s = Scope(c)
    check(
        not any(s.locked(r.id) for r in s.descendants(id)),
        423,
        "Есть заблокированный проект",
    )
    # Export of a partial tree needs a separately versioned branch format.
    root = s.get(id)
    check(
        root.level == 0
        and (c.op or any(g.role == "chief" and g.node_id == id for g in s.grants)),
        403,
    )
    data = s.tree(id)
    byid = {r["id"]: r for r in data["nodes"]}

    def fields(r):
        out = {
            "t": r["title"],
            "d": r["description"],
            "o": r["responsible"],
            "s": r["start"],
            "e": r["end"],
            "st": r["map_status"],
            "n": r["notes"],
        }
        symbols = {"result": "→", "related": "~", "same": "="}
        out["l"] = " ".join(
            symbols[x["kind"]] + " " + byid[x["target_id"]]["code"]
            for x in data["relations"]
            if x["source_id"] == r["id"]
        )
        return {k: v for k, v in out.items() if v is not None and v != ""}

    c.log("harada.export", id)
    return dict(
        kind="harada-plan",
        v=1,
        year=root.year,
        root=fields(byid[id]),
        nodes={r["code"]: fields(r) for r in data["nodes"] if r["id"] != id},
        inbox=root.extras.get("inbox", []),
        ref=root.extras.get("ref", []),
        people=root.extras.get("people", []),
    )


@router.get("/harada/operator/plans")
def legacy_plans(c=Auth):
    check(not clean(), 404)
    feature(c)
    c.platform()
    return {
        "items": [
            dict(r)
            for r in c.db.execute(
                select(plan.c.id, plan.c.name, plan.c.status).where(
                    plan.c.tenant_id == c.tid
                )
            ).mappings()
        ]
    }


@router.get("/harada/operator/plans/{id}/tasks")
def legacy_tasks(id: str, c=Auth):
    check(not clean(), 404)
    feature(c)
    c.platform()
    p = one(c.db, plan, tenant_id=c.tid, id=id)
    check(p, 404)
    check(p.status != "blocked", 423)
    return {
        "items": [
            dict(r)
            for r in c.db.execute(
                select(item.c.id, item.c.name, item.c.parent_id).where(
                    item.c.tenant_id == c.tid,
                    item.c.plan_id == id,
                    item.c.kind == "task",
                    item.c.deleted_at.is_(None),
                )
            ).mappings()
        ]
    }


@router.post("/harada/operator/projects/{id}/reconcile")
def reconcile(id: str, b: LinkPlan, c=Auth):
    check(not clean(), 404)
    s = Scope(c)
    c.platform()
    project = s.get(id, True)
    check(project.level == 2, 422)
    p = one(c.db, plan, tenant_id=c.tid, id=b.plan_id)
    check(p, 404)
    check(p.status != "blocked", 423)
    check(
        not one(c.db, binding, tenant_id=c.tid, plan_id=p.id)
        and not one(c.db, binding, tenant_id=c.tid, node_id=id),
        409,
        "Привязка уже существует",
    )
    legacy = set(
        c.db.scalars(
            select(item.c.id).where(
                item.c.tenant_id == c.tid,
                item.c.plan_id == p.id,
                item.c.kind == "task",
                item.c.deleted_at.is_(None),
            )
        )
    )
    check(
        set(b.tasks.values()) == legacy and len(b.tasks) == len(legacy),
        422,
        "Нужно однозначно сопоставить все существующие задачи",
    )
    for key in b.tasks:
        n = s.get(key, True)
        check(n.level == 3 and n.parent_id == id, 422)
    bid = uid()
    bump(c, project, b.version)
    c.db.execute(
        binding.insert().values(id=bid, tenant_id=c.tid, node_id=id, plan_id=p.id)
    )
    for nid, iid in b.tasks.items():
        c.db.execute(
            task_binding.insert().values(
                tenant_id=c.tid, binding_id=bid, node_id=nid, plan_id=p.id, item_id=iid
            )
        )
    c.log("harada.reconcile", id, count=len(legacy))
    return {"id": bid, "count": len(legacy), "execution_moved": False}


@router.get("/harada/nodes/{id}/execution")
def execution(id: str, c=Auth):
    check(clean(), 404)
    s = Scope(c)
    n = s.get(id)
    check(n.level in (2, 3), 422)
    m = one(c.db, task_binding, tenant_id=c.tid, node_id=id) if n.level == 3 else None
    _, p = he.bound_plan(c, n.parent_id if n.level == 3 else id)
    c.workspace(p.workspace_id)
    return {
        "workspace_id": p.workspace_id,
        "plan_id": p.id,
        "item_id": m.item_id if m else None,
        "blocked": p.status == "blocked",
    }

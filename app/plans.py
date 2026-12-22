"""§5, §15. Each request authorizes the workspace before reading plan content."""

from collections import OrderedDict
from datetime import date, datetime, timedelta
from threading import Lock
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse, Response
from sqlalchemy import or_, select

from . import contracts as dto
from . import events
from .access import Auth, Page, check, now, one
from .domain import (
    COST,
    DATES,
    PARENT,
    activity_budget,
    amount,
    followers,
    graph,
    health,
    progress,
)
from .harada_acl import clean
from .orgs import Version
from .schema_001 import account, member, uid
from .schema_005 import cover, dep, issue, plan
from .schema_010 import item

router = APIRouter(tags=["И2"])


def section(kind):
    return "subgoals" if kind == "subgoal" else "structure"


def changes(b):
    data = b.model_dump(exclude_unset=True, exclude={"version"})
    check(data, 422, "Не выбраны поля")
    for field in {
        "name",
        "goal",
        "severity",
        "status",
        "cost_plan",
        "cost_fact",
        "cost_type",
    } & data.keys():
        check(data[field] is not None, 422)
    if "purchases" in data:
        check(data["purchases"] is not None, 422, "Передайте список закупок")
        for row in data["purchases"]:
            row["name"] = row["name"].strip()
            check(row["name"], 422, "Укажите наименование закупки")
        total = sum(row["amount"] for row in data["purchases"])
        check(total <= 2**63 - 1, 422, "Сумма закупок превышает допустимую")
        check(
            "cost_plan" not in data or data["cost_plan"] == total,
            422,
            "Плановая сумма равна сумме закупок",
        )
        data["cost_plan"] = total
    return data


class Plan:
    def __init__(self, plan_id: str, c=Auth):
        self._load(plan_id, c)

    @classmethod
    def for_block(cls, plan_id, c):
        obj = cls.__new__(cls)
        obj._load(plan_id, c, blocked_console=True)
        return obj

    @classmethod
    def for_dilts(cls, plan_id, c):
        obj = cls.__new__(cls)
        obj._load(plan_id, c, blocked_console="dilts")
        return obj

    def _load(self, plan_id, c, blocked_console=False):
        self.c = c
        self.db = c.db
        c.scope()
        p = self.p = one(self.db, plan, tenant_id=c.tid, id=plan_id)
        check(p, 404)
        self.w = c.workspace(p.workspace_id)
        if blocked_console:
            if blocked_console == "dilts":
                check(not c.op and not c.s.impersonated, 403)
            else:
                check(
                    (
                        "dilts:admin" in c.rights(self.w)
                        if clean()
                        else c.role == "org_admin"
                    )
                    and not c.s.impersonated,
                    403,
                )
            check(p.status == "blocked", 422, "План не заблокирован")
        else:
            check(p.status != "blocked", 423, "План заблокирован")
        self.rights = c.rights(self.w)
        self.date_changes = set()
        self.before_tree = None
        self.money = "budget:read" in self.rights
        self.project_member = False
        if clean():
            from .harada_acl import project_for_workspace, role_for

            b = project_for_workspace(self.db, c.tid, self.w.id)
            self.project_member = (
                role_for(self.db, c.tid, c.uid, b.node_id)[0] == "project_member"
            )

    def write(self, key):
        check(
            self.w.status == "active"
            and self.p.status == "active"
            and key + ":write" in self.rights
        )

    def query(self, t):
        return (
            select(t)
            .where(
                t.c.tenant_id == self.c.tid,
                t.c.plan_id == self.p.id,
                t.c.deleted_at.is_(None),
            )
            .order_by(t.c.id)
        )

    def rows(self, t, **kw):
        return self.db.execute(self.query(t).filter_by(**kw)).mappings().all()

    def get(self, t, id):
        x = self.db.execute(self.query(t).where(t.c.id == id)).mappings().first()
        check(x, 404)
        return x

    def public(self, row):
        hidden = {"deleted_at", "author_id"}
        if not self.money or (
            clean() and row.get("kind") in ("task", "subgoal", "milestone")
        ):
            hidden |= COST
        return {k: v for k, v in row.items() if k not in hidden}

    def verify(self, row, version, fields):
        if version == row.version:
            return
        self.c.request.state.conflict = (
            self.c.tid,
            self.c.uid,
            self.w.id,
            self.p.id,
            bool(COST.intersection(fields)),
        )
        current = self.public(row)
        if "depends_on" in fields:
            current["depends_on"] = [
                x.depends_on_id for x in self.rows(dep, item_id=row.id)
            ]
        if "issue_ids" in fields:
            current["issue_ids"] = [
                x.issue_id for x in self.rows(cover, milestone_id=row.id)
            ]
        author = one(self.db, account, id=row.author_id)
        check(
            False,
            409,
            "Ваша версия устарела",
            dict(
                current=current,
                conflicts=list(fields),
                author=author.display_name if author else "Планировщик",
            ),
        )

    def insert(self, t, **fields):
        if t is item and self.before_tree is None:
            self.before_tree = events.tree_snapshot(self)
        id = uid()
        self.db.execute(
            t.insert().values(
                id=id,
                tenant_id=self.c.tid,
                plan_id=self.p.id,
                author_id=self.c.uid,
                **fields,
            )
        )
        row = self.get(t, id)
        if t in (item, issue):
            events.history(self, t, id, {}, row, "create")
        return row

    def update(self, t, row, version, values, fields=None, mirror=True):
        if t is item and self.project_member:
            self.own_item(row)
            check(
                "assignee_id" not in values or values["assignee_id"] == self.c.uid,
                403,
                "Назначение только на себя",
            )
        self.verify(row, version, fields or list(values))
        if (
            t is item
            and self.before_tree is None
            and (
                {"status", "deleted_at", "start", "end", "assignee_id"} & values.keys()
            )
        ):
            self.before_tree = events.tree_snapshot(self)
        q = t.update().where(
            t.c.tenant_id == self.c.tid, t.c.id == row.id, t.c.version == version
        )
        if t is not plan:
            q = q.where(t.c.plan_id == self.p.id)
        check(
            self.db.execute(
                q.values(**values, author_id=self.c.uid, version=version + 1)
            ).rowcount
            == 1,
            409,
        )
        if values:
            deleted = "deleted_at" in values
            events.history(
                self,
                t,
                row.id,
                row,
                {} if deleted else {**row, **values},
                "delete" if deleted else "update",
            )
        if clean() and mirror and t is item and row.kind == "task":
            from .harada_execution import mirror_from_execution

            mirror_from_execution(self, row, values)
        return self.public(dict(row, **values, version=version + 1))

    def bump(self, action, key, **meta):
        self.db.execute(
            plan.update()
            .where(plan.c.tenant_id == self.c.tid, plan.c.id == self.p.id)
            .values(revision=plan.c.revision + 1)
        )
        events.dispatch(self)
        self.c.log(action, key, plan_id=self.p.id, **meta)

    def own_item(self, row):
        if self.project_member:
            check(
                row.kind not in ("task", "subgoal"),
                403,
                "Задачи карты редактирует руководитель",
            )
        if self.project_member and row.kind in ("activity", "milestone"):
            a = row if row.kind == "activity" else self.get(item, row.parent_id)
            check(a.assignee_id == self.c.uid, 403, "Только собственные мероприятия")

    def eligible(self, id):
        if id is None:
            return
        if clean():
            from .harada_acl import access

            check("assignable" in access(self.db, self.c.tid, id, self.w.id), 404)
        m = self.c.get(member, workspace_id=self.w.id, account_id=id)
        check(
            m.ws_role != "ws_guest",
            422,
            "Гость не может быть исполнителем или владельцем риска",
        )

    def nodes(self):
        return {x.id: x for x in self.rows(item)}

    def edges(self):
        return [(r.depends_on_id, r.item_id) for r in self.rows(dep)]

    def validate(self, data, old=None):
        x = {**(old or {}), **data}
        if DATES.intersection(data):
            self.write("gantt")
            for a, b in [("start", "end"), ("fact_start", "fact_end")]:
                check(
                    not x.get(a) or not x.get(b) or x[a] <= x[b],
                    422,
                    "Окончание раньше начала",
                )
        if COST.intersection(data):
            self.write("budget")
            check(
                not clean() or x["kind"] == "activity",
                422,
                "Смета задаётся только для мероприятий; остальные уровни рассчитываются автоматически",
            )
            if x.get("purchases") is not None:
                check(
                    x["cost_plan"] == sum(r["amount"] for r in x["purchases"]),
                    422,
                    "Изменяйте плановую сумму через позиции закупок",
                )
            repeated = x.get("cost_type") == "recurring"
            check(
                all(
                    bool(x.get(k)) == repeated
                    for k in ("recurrence_period", "recurrence_count")
                ),
                422,
                "Проверьте период и число повторений",
            )
        check(
            (x["kind"] == "milestone") == bool(x.get("milestone_type")),
            422,
            "Проверьте тип вехи",
        )

    def retire(self, t, condition):
        self.db.execute(
            t.update()
            .where(
                t.c.tenant_id == self.c.tid,
                t.c.plan_id == self.p.id,
                t.c.deleted_at.is_(None),
                condition,
            )
            .values(deleted_at=now(), version=t.c.version + 1, author_id=self.c.uid)
        )


P = Depends(Plan)


@router.get("/workspaces/{id}/plans")
def list_plans(id: str, c=Auth, page=Page):
    c.workspace(id)
    q = (
        select(plan.c.id, plan.c.name, plan.c.status, plan.c.version)
        .where(plan.c.tenant_id == c.tid, plan.c.workspace_id == id)
        .order_by(plan.c.id)
    )
    return page(
        c.db,
        q,
        lambda p: dict(id=p.id, status=p.status) if p.status == "blocked" else dict(p),
    )


@router.post("/workspaces/{id}/plans")
def create(id: str, b: dto.NewPlan, c=Auth):
    w = c.workspace(id, "members:write", True)
    if w.type != "team":
        q = select(plan.c.id).where(
            plan.c.tenant_id == c.tid, plan.c.workspace_id == id
        )
        if w.type == "project":
            q = q.where(plan.c.status != "archived")
        check(not c.db.scalar(q), 409, "В этом пространстве уже есть план")
    pid = uid()
    c.db.execute(
        plan.insert().values(
            id=pid, workspace_id=id, tenant_id=c.tid, author_id=c.uid, **b.model_dump()
        )
    )
    events.journal(c, id, pid, "create", "plan", pid, after=b.model_dump())
    c.log("plan.create", pid)
    return dict(id=pid, version=1, revision=1, **b.model_dump())


# Only cache immutable serialized plan representations after authorization.
# Cache key includes tenant, workspace, plan revision and budget permission.
_details = OrderedDict()
_details_lock = Lock()


@router.get("/plans/{plan_id}")
def detail(p=P):
    key = (p.c.tid, p.w.id, p.p.id, p.p.revision, p.p.version, p.money, clean())
    with _details_lock:
        cached = _details.get(key)
        if cached is not None:
            _details.move_to_end(key)
            return Response(cached, media_type="application/json")
    nodes = p.nodes()
    tree = tuple((x.id, x.parent_id, x.status) for x in nodes.values())
    total, scores = progress(p.c.tid, p.p.id, p.p.revision, tree)
    from .versions import baseline_fields

    public_items = [dict(p.public(x), progress=scores[x.id]) for x in nodes.values()]
    budget_summary = {}
    if clean() and p.money:
        roll = activity_budget(nodes.values())
        for x in public_items:
            sums = roll["items"][x["id"]]
            x["budget_planned"] = sums["planned"]
            x["budget_actual"] = sums["actual"]
            if x["kind"] != "activity":
                # Raw historical values are not the current budget; expose separately.
                for field in COST:
                    x.pop(field, None)
        budget_summary = {
            "budget_planned": roll["planned"],
            "budget_actual": roll["actual"],
            "budget_legacy_count": len(roll["legacy"]),
        }
    response = JSONResponse(
        baseline_fields(
            p,
            dict(
                **p.public(p.p),
                progress=total,
                items=public_items,
                **budget_summary,
                dependencies=[p.public(x) for x in p.rows(dep)],
                coverage=[p.public(x) for x in p.rows(cover)],
            ),
        )
    )

    with _details_lock:
        _details[key] = response.body
        _details.move_to_end(key)
        while len(_details) > 64:
            _details.popitem(last=False)
    return response


@router.patch("/plans/{plan_id}")
def edit_plan(b: dto.PlanEdit, p=P):
    values = changes(b)
    if "kanban_enabled" in values:
        from .execution import activate

        check(
            values == {"kanban_enabled": True},
            422,
            "Включение Канбана — отдельная операция",
        )
        return activate(p, b.version)
    check(not clean(), 403, "Название и цель проекта изменяются в карте")
    p.write("goal")
    out = p.update(plan, p.p, b.version, values)
    p.bump("plan.update", p.p.id)
    out["revision"] += 1
    return out


@router.get("/plans/{plan_id}/health")
def inspect_plan(p=P):
    return health(p.nodes(), p.edges(), p.rows(issue), p.rows(cover))


@router.get("/plans/{plan_id}/budget")
def budget(p=P):
    check(p.money)
    if clean():
        nodes = p.rows(item)
        roll = activity_budget(nodes)
        from .versions import budget_baseline

        return budget_baseline(
            p,
            {
                "items": [
                    dict(
                        id=x.id,
                        name=x.name,
                        kind=x.kind,
                        parent_id=x.parent_id,
                        purchases=(x.purchases or []) if x.kind == "activity" else [],
                        **roll["items"][x.id],
                    )
                    for x in nodes
                ],
                "planned": roll["planned"],
                "actual": roll["actual"],
                "legacy": [
                    dict(
                        id=x.id,
                        name=x.name,
                        kind=x.kind,
                        planned=amount(x, "cost_plan"),
                        actual=amount(x, "cost_fact"),
                        purchases=x.purchases or [],
                    )
                    for x in roll["legacy"]
                ],
            },
        )
    rows = [
        dict(
            id=x.id,
            name=x.name,
            purchases=x.purchases or [],
            planned=amount(x, "cost_plan"),
            actual=amount(x, "cost_fact"),
        )
        for x in p.rows(item)
    ]
    from .versions import budget_baseline

    return budget_baseline(
        p,
        dict(
            items=rows,
            planned=sum(x["planned"] for x in rows),
            actual=sum(x["actual"] for x in rows),
        ),
    )


@router.post("/plans/{plan_id}/items")
def add(b: dto.NewItem, p=P):
    check(
        not clean() or b.kind not in ("subgoal", "task"),
        403,
        "Задачи создаются в карте",
    )
    p.write(section(b.kind))
    data = changes(b)
    p.validate(data)
    parent = p.get(item, b.parent_id) if b.parent_id else None
    check(
        PARENT[b.kind] == (parent.kind if parent else None),
        422,
        "Нарушена иерархия дерева",
    )
    if b.kind in ("subgoal", "task"):
        slots = {r.slot for r in p.rows(item, parent_id=b.parent_id)}
        check(len(slots) < 8, 422, "Лимит метода — восемь элементов на этом уровне")
        check(
            b.slot is not None and b.slot not in slots,
            422,
            "Выберите свободную ячейку 0–7",
        )
    else:
        check(b.slot is None, 422, "Ячейка доступна только для подцели или задачи")
    if p.project_member:
        if b.kind == "activity":
            check(not b.assignee_id or b.assignee_id == p.c.uid, 403)
            data["assignee_id"] = p.c.uid
        elif b.kind == "milestone":
            p.own_item(parent)
    p.eligible(data.get("assignee_id"))
    if p.p.kanban_enabled and b.kind == "activity":
        data["kanban_stage"] = "planned"
    x = p.insert(item, **data)
    p.bump("item.create", x.id)
    return p.public(x)


BASE = "/plans/{plan_id}/items/{item_id}"


@router.patch(BASE)
def edit(item_id: str, b: dto.EditItem, p=P):
    x = p.get(item, item_id)
    data = changes(b)
    if data.keys() - DATES - COST:
        p.write(section(x.kind))
    if COST.intersection(data):
        p.write("budget")
    if DATES.intersection(data):
        p.write("gantt")
    p.verify(x, b.version, list(data))
    p.validate(data, x)
    if (
        p.p.kanban_enabled
        and x.kind == "activity"
        and x.kanban_stage not in ("planned", "done")
    ):
        check(
            all((data.get(f, x[f]) is not None) for f in ("start", "end")),
            422,
            "Для начатого мероприятия нужны обе плановые даты",
        )
    out = p.update(item, x, b.version, data)
    p.bump("item.update", x.id)
    return out


@router.patch(BASE + "/status")
def status(item_id: str, b: dto.SetStatus, p=P):
    x = p.get(item, item_id)
    p.write(section(x.kind))
    check(
        not (p.p.kanban_enabled and x.kind == "activity"),
        422,
        "Статус мероприятия меняется только через Канбан",
    )
    p.verify(x, b.version, ["status", "reason"])
    check(b.status != "blocked" or b.reason, 422, "Укажите причину блокировки")
    data = dict(status=b.status, reason=b.reason if b.status == "blocked" else None)
    if x.status != b.status and b.status in ("in_progress", "done"):
        key = "fact_start" if b.status == "in_progress" else "fact_end"
        if not x[key]:
            data[key] = datetime.now(ZoneInfo(p.c.company.timezone)).date().isoformat()
        merged = {**x, **data}
        check(
            not merged["fact_start"]
            or not merged["fact_end"]
            or merged["fact_start"] <= merged["fact_end"],
            422,
            "Проверьте фактические даты",
        )
    out = p.update(item, x, b.version, data, ["status", "reason"])
    p.bump("item.status", x.id)
    return out


@router.patch(BASE + "/assignee")
def assign(item_id: str, b: dto.Assign, p=P):
    x = p.get(item, item_id)
    p.write(section(x.kind))
    p.eligible(b.assignee_id)
    out = p.update(item, x, b.version, dict(assignee_id=b.assignee_id))
    p.bump("item.assign", x.id)
    return out


@router.put(BASE + "/deps")
def dependencies(item_id: str, b: dto.Dependencies, p=P):
    p.write("gantt")
    x = p.get(item, item_id)
    p.verify(x, b.version, ["depends_on"])
    nodes = p.nodes()
    check(set(b.depends_on) <= nodes.keys(), 404)
    check(len(set(b.depends_on)) == len(b.depends_on), 422)
    edges = [e for e in p.edges() if e[1] != x.id] + [(k, x.id) for k in b.depends_on]
    try:
        graph(nodes, edges)
    except ValueError as e:
        check(False, 422, str(e))
    events.journal(
        p.c,
        p.w.id,
        p.p.id,
        "dependencies",
        "plan_item",
        x.id,
        dict(depends_on=[r.depends_on_id for r in p.rows(dep, item_id=x.id)]),
        dict(depends_on=b.depends_on),
    )
    p.retire(dep, dep.c.item_id == x.id)
    for k in b.depends_on:
        p.insert(dep, item_id=x.id, depends_on_id=k)
    out = p.update(item, x, b.version, {}, ["depends_on"])
    p.bump("item.dependencies", x.id)
    return dict(out, depends_on=b.depends_on)


@router.post(BASE + "/shift")
def shift(item_id: str, b: dto.Shift, p=P):
    p.write("gantt")
    check(b.days, 422, "Укажите ненулевой сдвиг")
    nodes = p.nodes()
    check(item_id in nodes and b.followers.keys() <= nodes.keys(), 404)
    check(
        b.followers.keys() <= followers(item_id, graph(nodes, p.edges())),
        422,
        "Выберите только зависимые элементы",
    )
    out = []
    for key, version in {item_id: b.version, **b.followers}.items():
        x = nodes[key]
        try:
            values = {
                f: (date.fromisoformat(x[f]) + timedelta(days=b.days)).isoformat()
                for f in ("start", "end")
                if x[f]
            }
        except OverflowError:
            check(False, 422, "Дата вне диапазона")
        check(values, 422, "Для сдвига нужна дата")
        out.append(p.update(item, x, version, values))
    p.bump("item.shift", item_id)
    return out


@router.get("/plans/{plan_id}/issues")
def list_issues(p=P, page=Page):
    return page(p.db, p.query(issue), p.public)


@router.post("/plans/{plan_id}/issues")
def create_issue(b: dto.NewIssue, p=P):
    p.write("issues")
    p.eligible(b.owner_id)
    row = p.insert(issue, **b.model_dump())
    p.bump("issue.create", row.id)
    return p.public(row)


@router.patch("/plans/{plan_id}/issues/{issue_id}")
def edit_issue(issue_id: str, b: dto.EditIssue, p=P):
    p.write("issues")
    row = p.get(issue, issue_id)
    p.eligible(b.owner_id)
    out = p.update(issue, row, b.version, changes(b))
    p.bump("issue.update", row.id)
    return out


@router.delete("/plans/{plan_id}/issues/{issue_id}")
def delete_issue(issue_id: str, b: Version, p=P):
    p.write("issues")
    row = p.get(issue, issue_id)
    p.update(issue, row, b.version, dict(deleted_at=now()))
    for edge in p.rows(cover, issue_id=row.id):
        m = p.get(item, edge.milestone_id)
        p.update(item, m, m.version, {}, ["issue_ids"])
    p.retire(cover, cover.c.issue_id == row.id)
    p.bump("issue.delete", row.id)
    return {"removed": True}


@router.put("/plans/{plan_id}/coverage")
def coverage(b: dto.Coverage, p=P):
    p.write("issues")
    x = p.get(item, b.milestone_id)
    check(x.kind == "milestone", 422, "Для покрытия выберите веху")
    p.verify(x, b.version, ["issue_ids"])
    ids = set(b.issue_ids)
    check(len(ids) == len(b.issue_ids), 422)
    check(ids <= {r.id for r in p.rows(issue)}, 404)
    events.journal(
        p.c,
        p.w.id,
        p.p.id,
        "coverage",
        "plan_item",
        x.id,
        dict(issue_ids=[r.issue_id for r in p.rows(cover, milestone_id=x.id)]),
        dict(issue_ids=b.issue_ids),
    )
    p.retire(cover, cover.c.milestone_id == x.id)
    for key in ids:
        p.insert(cover, milestone_id=x.id, issue_id=key)
    out = p.update(item, x, b.version, {}, ["issue_ids"])
    p.bump("coverage.update", x.id)
    return dict(out, issue_ids=b.issue_ids)


@router.delete(BASE)
def remove_item(item_id: str, b: Version, p=P):
    p.write("members")
    x = p.get(item, item_id)
    check(
        not clean() or x.kind not in ("subgoal", "task"),
        403,
        "Задачи очищаются в карте",
    )
    p.verify(x, b.version, ["deleted_at"])
    if p.p.kanban_enabled and x.kind == "activity":
        from .execution import has_history

        check(
            not has_history(p, x), 422, "Нельзя удалить карточку с историей исполнения"
        )
    check(not p.rows(item, parent_id=item_id), 409, "Сначала удалите дочерние элементы")
    for edge in p.rows(dep, depends_on_id=item_id):
        if edge.item_id != item_id:
            other = p.get(item, edge.item_id)
            p.update(item, other, other.version, {}, ["depends_on"])
    p.retire(dep, or_(dep.c.item_id == item_id, dep.c.depends_on_id == item_id))
    p.retire(cover, cover.c.milestone_id == item_id)
    p.update(item, x, b.version, dict(deleted_at=now()))
    p.bump("item.delete", x.id)
    return {"removed": True}

"""D48. Render exports only from an already permission-filtered document."""

import json
from html import escape
from io import BytesIO

from fastapi import APIRouter, Query
from fastapi.responses import Response
from openpyxl import Workbook
from sqlalchemy import or_, select
from weasyprint import HTML

from .access import Auth, check, one
from .domain import amount
from .plans import P, Plan
from .schema_001 import account, ws
from .schema_005 import issue, plan
from .schema_010 import item
from .versions import capture, redact

router = APIRouter(tags=["И4 · Экспорт и поиск"])


def document(p):
    check("export" in p.rights)
    s = redact(capture(p), p.money)
    for rows, key, name in (
        (s["items"], "assignee_id", "assignee_name"),
        (s["issues"], "owner_id", "owner_name"),
    ):
        for row in rows:
            a = one(p.db, account, id=row.pop(key)) if row.get(key) else None
            row.pop(key, None)
            row[name] = a.display_name if a else None
    p.c.log("plan.export", p.p.id)
    return s


def rubles(n):
    return f"{n // 100}.{n % 100:02d}"


def cell(ws, data):
    ws.append(data)
    for c in ws[ws.max_row]:
        if isinstance(c.value, str):
            c.data_type = "s"  # spreadsheet formula injection


def xlsx(docs):
    book = Workbook()
    tree = book.active
    tree.title = "Дерево"
    risks = book.create_sheet("Риски")
    edges = book.create_sheet("Связи")
    cell(
        tree,
        [
            "План",
            "ID",
            "Родитель",
            "Тип",
            "Слот",
            "Название",
            "Статус",
            "Начало",
            "Окончание",
            "Факт начала",
            "Факт окончания",
            "Исполнитель",
        ],
    )
    cell(risks, ["План", "ID", "Риск", "Важность", "Статус", "Владелец"])
    cell(edges, ["План", "Тип", "От", "К"])
    cost = None
    for d in docs:
        title = d["plan"]["name"]
        for x in d["items"]:
            cell(
                tree,
                [
                    title,
                    *[
                        x[k]
                        for k in (
                            "id",
                            "parent_id",
                            "kind",
                            "slot",
                            "name",
                            "status",
                            "start",
                            "end",
                            "fact_start",
                            "fact_end",
                            "assignee_name",
                        )
                    ],
                ],
            )
            if "cost_plan" in x:
                if cost is None:
                    cost = book.create_sheet("Смета")
                    cell(
                        cost,
                        [
                            "План",
                            "Элемент",
                            "План коп.",
                            "Факт коп.",
                            "Тип",
                            "Период",
                            "Количество",
                            "Итого план",
                            "Итого факт",
                            "Позиции закупок (руб.)",
                        ],
                    )
                cell(
                    cost,
                    [
                        title,
                        x["name"],
                        x["cost_plan"],
                        x["cost_fact"],
                        x["cost_type"],
                        x["recurrence_period"],
                        x["recurrence_count"],
                        amount(x, "cost_plan"),
                        amount(x, "cost_fact"),
                        "\n".join(
                            f"{r['name']}: {rubles(r['amount'])}"
                            for r in (x.get("purchases") or [])
                        ),
                    ],
                )
        for x in d["issues"]:
            cell(
                risks,
                [
                    title,
                    *[x[k] for k in ("id", "name", "severity", "status", "owner_name")],
                ],
            )
        for x in d["dependencies"]:
            cell(edges, [title, "Зависимость", x["depends_on_id"], x["item_id"]])
        for x in d["coverage"]:
            cell(edges, [title, "Покрытие", x["milestone_id"], x["issue_id"]])
    for sheet in book:
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for col in sheet.columns:
            sheet.column_dimensions[col[0].column_letter].width = min(
                45, max(13, max(len(str(c.value or "")) for c in col) + 2)
            )
    f = BytesIO()
    book.save(f)
    return f.getvalue()


def pdf(d):
    e = lambda x: escape(str(x if x is not None else "—"))
    html = f"<h1>{e(d['plan']['name'])}</h1><p>{e(d['plan']['goal'])}</p><h2>График работ</h2><table><thead><tr><th>Элемент</th><th>Плановые сроки</th><th>Факт</th><th>Гант</th></tr></thead><tbody>"
    from datetime import date

    days = [
        date.fromisoformat(x[k]) for x in d["items"] for k in ("start", "end") if x[k]
    ]
    minimum = min(days) if days else None
    span = (max(days) - minimum).days + 1 if days else 1
    for x in d["items"]:
        left = 0
        width = 0
        if x["start"] or x["end"]:
            start = date.fromisoformat(x["start"] or x["end"])
            end = date.fromisoformat(x["end"] or x["start"])
            left = 100 * (start - minimum).days / span
            width = 100 * ((end - start).days + 1) / span
        html += f'<tr><td>{e(x["name"])}</td><td>{e(x["start"])} — {e(x["end"])}</td><td>{e(x["fact_start"])} — {e(x["fact_end"])}</td><td><div class="track"><div class="bar" style="margin-left:{left}%;width:{width}%"></div></div></td></tr>'
    html += (
        "</tbody></table><h2>Риски</h2><ul>"
        + "".join(
            f"<li>{e(r['name'])} · {e(r['severity'])} · {e(r['status'])}</li>"
            for r in d["issues"]
        )
        + "</ul>"
    )
    if any("cost_plan" in x for x in d["items"]):
        html += (
            "<h2>Смета (копейки)</h2><table><tr><th>Элемент</th><th>План</th><th>Факт</th></tr>"
            + "".join(
                f"<tr><td>{e(x['name'])}<br>{e('; '.join(r['name'] + ' — ' + rubles(r['amount']) + ' руб.' for r in (x.get('purchases') or [])))}</td><td>{amount(x, 'cost_plan')}</td><td>{amount(x, 'cost_fact')}</td></tr>"
                for x in d["items"]
            )
            + "</table>"
        )
    return HTML(
        string='<html lang="ru"><meta charset="utf-8"><style>@page{size:A4;margin:18mm}body{font-family:DejaVu Sans,sans-serif;font-size:10pt}h1{color:#174c42}table{width:100%;border-collapse:collapse;table-layout:fixed}td,th{padding:5px;border-bottom:1px solid #c9d4ce;overflow-wrap:anywhere}tr{break-inside:avoid}.track{background:#e2eee7;width:100%;height:8px}.bar{height:8px;background:#174c42}</style>'
        + html
        + "</html>",
        url_fetcher=lambda *a, **k: (_ for _ in ()).throw(
            ValueError("external resources disabled")
        ),
    ).write_pdf()


def file(raw, ext, mime):
    return Response(
        raw,
        media_type=mime,
        headers={"Content-Disposition": f'attachment; filename="caesar.{ext}"'},
    )


def render(docs, fmt, single=False):
    if fmt == "json":
        return file(
            json.dumps(
                docs[0] if single else {"schema_version": 2, "plans": docs},
                ensure_ascii=False,
            ),
            "json",
            "application/json",
        )
    if fmt == "xlsx":
        return file(
            xlsx(docs),
            "xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    check(fmt == "pdf" and single, 422)
    return file(pdf(docs[0]), "pdf", "application/pdf")


@router.get("/plans/{plan_id}/export.json")
def json_export(p=P):
    return render([document(p)], "json", True)


@router.get("/plans/{plan_id}/export.xlsx")
def excel_export(p=P):
    return render([document(p)], "xlsx", True)


@router.get("/plans/{plan_id}/export.pdf")
def pdf_export(p=P):
    return render([document(p)], "pdf", True)


def docs(c, w):
    rows = c.db.execute(
        select(plan.c.id, plan.c.status).where(
            plan.c.tenant_id == c.tid, plan.c.workspace_id == w.id
        )
    ).all()
    check(all(r.status != "blocked" for r in rows), 423, "Есть заблокированный план")
    return [document(Plan(r.id, c)) for r in rows]


@router.get("/workspaces/{id}/export")
def workspace_export(id: str, format: str = "json", c=Auth):
    w = c.workspace(id, "export")
    return render(docs(c, w), format)


@router.get("/orgs/current/export")
def org_export(format: str = "json", c=Auth):
    c.scope(True)
    rows = c.db.execute(c.query(ws)).mappings().all()
    return render([d for w in rows for d in docs(c, w)], format)


@router.get("/workspaces/{id}/search")
def search(
    id: str, q: str, limit: int = Query(50, ge=1), offset: int = Query(0, ge=0), c=Auth
):
    c.workspace(id)
    matches = []
    for p in c.db.execute(
        select(plan).where(
            plan.c.tenant_id == c.tid,
            plan.c.workspace_id == id,
            plan.c.status != "blocked",
        )
    ).mappings():
        for t, fields, kind in (
            (plan, ["name", "goal"], "plan"),
            (item, ["name"], "item"),
            (issue, ["name"], "issue"),
        ):
            query = select(t.c.id, t.c.name).where(
                t.c.tenant_id == c.tid,
                or_(*[t.c[k].contains(q, autoescape=True) for k in fields]),
            )
            query = (
                query.where(t.c.id == p.id)
                if t is plan
                else query.where(t.c.plan_id == p.id, t.c.deleted_at.is_(None))
            )
            matches.extend(
                dict(id=r.id, name=r.name, kind=kind, plan_id=p.id)
                for r in c.db.execute(query)
            )
    # use the same validated page dependency via a small in-memory result
    return {"total": len(matches), "items": matches[offset : offset + limit]}

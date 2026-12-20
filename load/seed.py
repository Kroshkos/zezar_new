"""Run only with an empty isolated DATA_DIR; never seed a real installation."""

import json
import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import select

from app.access import digest, now, token
from app.db import data, engine
from app.schema_001 import account, member, org, session, tenant, uid, ws
from app.schema_005 import item, plan

assert os.environ.get("LOAD_FIXTURE") == "yes"
data.mkdir(parents=True, exist_ok=True)
command.upgrade(Config("alembic.ini"), "head")
out = []
with engine.begin() as db:
    assert not db.scalar(select(tenant.c.id).limit(1)), "Use an empty DB"
    tid, w, p = uid(), uid(), uid()
    db.execute(tenant.insert().values(id=tid, tenant_id=tid, name="Load fixture"))
    for i in range(30):
        aid = uid()
        raw = token()
        csrf = token()
        db.execute(
            account.insert().values(
                id=aid,
                yandex_sub=aid,
                email=f"{i}@invalid.test",
                display_name=f"Test {i}",
                status="active",
            )
        )
        db.execute(
            org.insert().values(
                tenant_id=tid, account_id=aid, org_role="org_admin", status="active"
            )
        )
        db.execute(
            session.insert().values(
                tenant_id=tid,
                account_id=aid,
                digest=digest(raw),
                csrf_token=csrf,
                expires_at=now() + 2592000,
            )
        )
        out.append(dict(cookie=raw, csrf=csrf, aid=aid))
    db.execute(
        ws.insert().values(
            id=w,
            tenant_id=tid,
            name="Load fixture",
            type="team",
            created_by=out[0]["aid"],
        )
    )
    db.execute(
        plan.insert().values(
            id=p,
            tenant_id=tid,
            workspace_id=w,
            name="Load fixture",
            author_id=out[0]["aid"],
        )
    )
    rows = []
    for a in range(8):
        s = uid()
        rows.append(dict(id=s, kind="subgoal", parent_id=None, slot=a))
        for b in range(8):
            t = uid()
            rows.append(dict(id=t, kind="task", parent_id=s, slot=b))
            for j in range(7 if a < 7 else 5):
                rows.append(dict(id=uid(), kind="activity", parent_id=t, slot=None))
    for index, r in enumerate(rows):
        db.execute(
            item.insert().values(
                tenant_id=tid,
                plan_id=p,
                author_id=out[0]["aid"],
                name=f"Item {index}",
                start="2026-12-01",
                end="2026-12-31",
                **r,
            )
        )
    for index, r in enumerate(out):
        r.update(plan=p, item=rows[index]["id"])
    Path(os.environ["LOAD_ACCOUNTS"]).write_text(json.dumps(out))
    print("seeded", len(rows), "items")
    if os.getenv("LOAD_SCHEDULER") == "yes":
        from datetime import date, timedelta

        for a in out:
            db.execute(
                member.insert().values(
                    tenant_id=tid,
                    workspace_id=w,
                    account_id=a["aid"],
                    ws_role="ws_editor",
                )
            )
        for index in range(10):
            pid, sub, task = uid(), uid(), uid()
            db.execute(
                plan.insert().values(
                    id=pid,
                    tenant_id=tid,
                    workspace_id=w,
                    name=f"Schedule {index}",
                    author_id=out[0]["aid"],
                    kanban_enabled=True,
                )
            )
            for key, kind, parent in ((sub, "subgoal", None), (task, "task", sub)):
                db.execute(
                    item.insert().values(
                        id=key,
                        tenant_id=tid,
                        plan_id=pid,
                        name=kind,
                        kind=kind,
                        parent_id=parent,
                        slot=0,
                        author_id=out[0]["aid"],
                    )
                )
            cards = [
                dict(
                    id=uid(),
                    tenant_id=tid,
                    plan_id=pid,
                    kind="activity",
                    parent_id=task,
                    name=f"Card {j}",
                    slot=None,
                    author_id=out[0]["aid"],
                    assignee_id=out[j % 30]["aid"],
                    kanban_stage="planned",
                    start=(date.today() - timedelta(days=4)).isoformat(),
                    end=(date.today() - timedelta(days=2)).isoformat(),
                )
                for j in range(500)
            ]
            db.execute(item.insert(), cards)
        print("seeded 5000 overdue Kanban cards")

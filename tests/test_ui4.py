"""§10 D59, D69 and §2.1 / §3.3 D23, D30. Real Vite build over HTTPS."""

import os
import socket
import subprocess
import threading
import time

import pytest
import uvicorn
from playwright.sync_api import expect, sync_playwright
from test_i2 import add, create, ok
from test_i4 import team
from test_i5 import day, fixture

from app.db import engine
from app.main import app
from app.schema_001 import org
from app.schema_002 import dep, item


@pytest.fixture
def browser_login(tmp_path, monkeypatch):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    key, cert = tmp_path / "key.pem", tmp_path / "cert.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
            "-subj",
            "/CN=localhost",
        ],
        check=True,
        capture_output=True,
    )
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    origin = "https://127.0.0.1:" + str(sock.getsockname()[1])
    monkeypatch.setenv("YANDEX_REDIRECT_URI", origin + "/auth/yandex/callback")
    server = uvicorn.Server(
        uvicorn.Config(
            app, ssl_keyfile=str(key), ssl_certfile=str(cert), log_level="error"
        )
    )
    thread = threading.Thread(
        target=server.run, kwargs={"sockets": [sock]}, daemon=True
    )
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.03)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                executable_path=os.getenv("CHROMIUM_PATH") or None
            )

            def login(name, fallback=False, *, start=False, handle=None):
                ctx = browser.new_context(
                    ignore_https_errors=True, viewport={"width": 1280, "height": 800}
                )
                ctx.add_cookies(
                    [dict(name="__Host-session", value=name, url=origin, secure=True)]
                )
                page = ctx.new_page()
                page.set_default_timeout(7000)
                page.on("dialog", handle or (lambda dialog: dialog.accept()))
                page.add_init_script("""
                new MutationObserver((_,observer)=>{
                  if(document.querySelector(".workspace,.harada,nav[aria-label='Основное меню']")){
                    observer.disconnect()
                    requestAnimationFrame(()=>requestAnimationFrame(()=>{
                      window.readyMs=performance.now();document.body.dataset.ready="yes"
                    }))
                  }
                }).observe(document,{subtree:true,childList:true})
                """)
                if fallback:
                    page.add_init_script(
                        "window.WebSocket=class {constructor(){throw new Error('offline')}}"
                    )
                page.goto(origin)
                page.locator('body[data-ready="yes"]').wait_for()
                if start:
                    return page
                page.get_by_text("Открыть планы").click()
                page.locator('nav[aria-label="Планы"]').get_by_role(
                    "button", name="План", exact=True
                ).click()
                return page

            yield login
            browser.close()
    finally:
        server.should_exit = True
        thread.join(5)
        sock.close()


@pytest.mark.e2e
@pytest.mark.parametrize("role", ["org_manager", "ws_manager"])
def test_manager_ui(client, browser_login, role):
    a, u, p, *_ = fixture(
        client, member_role="ws_viewer" if role == "org_manager" else "ws_manager"
    )
    if role == "org_manager":
        with engine.begin() as db:
            db.execute(
                org.update()
                .where(org.c.tenant_id == "a", org.c.account_id == "u")
                .values(org_role=role)
            )
    hidden = team(a, "Чужое пространство")
    assert u.get("workspaces/" + hidden + "/plans").status_code == 404
    ok(a.post(p + "/issues", json=dict(name="Риск поставки", severity="high")))
    page = browser_login("u")
    expect(page.get_by_text("Чужое пространство")).to_have_count(0)
    expect(page.locator(".metrics")).to_be_visible()
    title = "Проблемы" if role == "org_manager" else "Ближайшие вехи"
    kpi = page.locator(".metric").filter(has_text=title).last
    expect(kpi.locator("strong")).to_have_text("1")
    kpi.click()
    page.locator(".detailrow").click()
    if role == "org_manager":
        expect(page.locator("article[id^=issue-]")).to_contain_text("Риск поставки")
        expect(page.locator("#risk-form")).to_have_count(0)
    else:
        expect(page.locator(".editor h2")).to_have_text("milestone")


@pytest.mark.load
def test_gantt_500(client, browser_login):
    a = client("a")
    p = create(a)
    s = add(a, p, start=day(), end=day(60))
    t = add(a, p, "task", s["id"], start=day(), end=day(60))
    common = dict(tenant_id="a", plan_id=p.split("/")[-1], author_id="a")
    with engine.begin() as db:
        db.execute(
            item.insert(),
            [
                dict(
                    common,
                    id=f"event{i}",
                    name=f"Мероприятие {i:03}",
                    parent_id=t["id"],
                    kind="activity",
                    start=day(i % 55),
                    end=day(i % 55 + 1),
                )
                for i in range(498)
            ],
        )
        db.execute(
            dep.insert(),
            [
                dict(common, item_id=f"event{i}", depends_on_id=f"event{i - 1}")
                for i in range(1, 498)
                if i % 55
            ],
        )
    page = browser_login("a")
    expect(page.locator(".metrics")).to_be_visible()
    ready = page.evaluate("window.readyMs")
    times = []
    for _ in range(5):
        ms = page.get_by_role("button", name="Диаграмма Ганта", exact=True).evaluate("""
        async button=>{
          const start=performance.now()
          button.click()
          await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))
          return performance.now()-start
        }
        """)
        times.append(round(ms, 2))
        expect(page.locator(".gantt")).to_have_attribute("aria-rowcount", "501")
        first = page.locator(".gantt button.line").first
        expect(first).to_be_visible()
        first.press("End")
        last = page.locator('.gantt button[data-index="499"]')
        expect(last).to_be_focused()
        expect(last).to_be_in_viewport()
        last.press("Home")
        expect(page.locator('.gantt button[data-index="0"]')).to_be_focused()
        page.locator(".timeline").evaluate("el=>el.scrollTop=el.scrollHeight")
        expect(last).to_be_in_viewport()
        name = last.inner_text()
        last.click()
        expect(page.locator(".editor h2")).to_have_text(name)
        page.get_by_role("button", name="Обзор плана", exact=True).click()
        expect(page.locator(".metrics")).to_be_visible()
    print(
        "D59 Chromium",
        page.context.browser.version,
        "app ms",
        round(ready, 2),
        "Gantt ms",
        times,
    )
    page.get_by_role("button", name="Диаграмма Ганта", exact=True).click()
    page.set_viewport_size({"width": 390, "height": 844})
    search = page.get_by_label("Поиск на диаграмме")
    search.fill("мероприятие 497")
    expect(page.locator(".gantt button.line")).to_have_text("Мероприятие 497")
    search.clear()
    expect(page.locator(".gantt")).to_have_attribute("aria-rowcount", "501")
    page.get_by_role("button", name="Увеличить").click()
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    page.locator(".timeline").scroll_into_view_if_needed()
    page.locator(".timeline").evaluate("el=>el.scrollTop=el.scrollHeight")
    expect(page.locator('.gantt button[data-index="499"]')).to_be_in_viewport()
    assert ready < 2000
    assert max(times) < 100


@pytest.mark.load
@pytest.mark.parametrize("channel", ["WebSocket", "SSE"])
def test_delivery(client, browser_login, channel):
    """§6.4, D36/D59. Start before POST, stop on the other user's visible counter."""
    a, u, p, *_ = fixture(client)
    pid = p.split("/")[-1]
    page = browser_login("u", fallback=channel == "SSE")
    expect(page.locator(".presence")).to_contain_text(channel)
    expect(page.locator(".presence")).not_to_contain_text("Смотрят 0")
    times = []
    for i in range(1, 4):
        page.evaluate(
            """
        n=>{
          window.delivery=new Promise(resolve=>{
            const start=performance.now()
            const observer=new MutationObserver(()=>{
              if(document.querySelector(".plan-head button")?.textContent.trim()==="Обсудить план · "+n){
                observer.disconnect()
                requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(performance.now()-start)))
              }
            })
            observer.observe(document.querySelector(".plan-head"),{subtree:true,characterData:true,childList:true})
            setTimeout(()=>{observer.disconnect();resolve(5000)},5000)
          })
        }
        """,
            i,
        )
        ok(
            a.post(
                "comments",
                json=dict(
                    plan_id=pid,
                    target_kind="plan",
                    target_id=pid,
                    body=f"Сообщение {i}",
                ),
            )
        )
        times.append(round(page.evaluate("window.delivery"), 2))
    print("D59", channel, "ms", times)
    assert max(times) < 1000

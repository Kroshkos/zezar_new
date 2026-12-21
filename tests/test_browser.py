import socket
import subprocess
import threading
import time
from urllib.parse import parse_qs, urlparse

import pytest
import uvicorn
from playwright.sync_api import expect, sync_playwright

from app import auth
from app.db import engine
from app.main import app
from app.schema_001 import account


def picture():
    from io import BytesIO

    from PIL import Image

    stream = BytesIO()
    Image.new("RGB", (15, 15), "blue").save(stream, format="PNG")
    return stream.getvalue()


@pytest.mark.e2e
def test_browser(tmp_path, monkeypatch):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    # Provider is replaced at the HTTP boundary, no test route in production.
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
    with engine.begin() as db:
        db.execute(account.update().where(account.c.id == "o").values(operator=False))
    monkeypatch.setattr(
        auth, "identity", lambda code: dict(id=code, default_email=code + "@test")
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
            browser = pw.chromium.launch()

            def open_page(name, path):
                page = browser.new_context(
                    ignore_https_errors=True, viewport={"width": 390, "height": 844}
                ).new_page()

                def replace_login(route):
                    response = route.fetch(max_redirects=0)
                    state = parse_qs(urlparse(response.headers["location"]).query)[
                        "state"
                    ][0]
                    route.fulfill(
                        response=response,
                        headers={
                            **response.headers,
                            "location": origin
                            + "/auth/yandex/callback?state="
                            + state
                            + "&code="
                            + name,
                        },
                    )

                page.route("**/api/v1/auth/yandex/login*", replace_login)
                page.goto(origin + path)
                page.get_by_text("Войти через Яндекс").click()
                page.get_by_role("heading", name="Пространства").wait_for(timeout=5000)
                return page

            page = open_page("op", "/")
            page.set_default_timeout(4000)
            page.get_by_text("Новая организация").click()
            page.get_by_label("Название организации").fill("Альфа")
            page.get_by_text("Создать организацию").click()
            page.locator("select").first.select_option(label="Альфа")
            page.get_by_label("Название пространства").fill("Орбита")
            page.get_by_text("Создать пространство").click()
            expect(page.get_by_role("heading", name="Орбита")).to_be_visible()
            page.get_by_text("Пригласить по ссылке").click()
            page.locator("input[type=datetime-local]").fill("2099-01-01T10:00")
            page.get_by_text("Создать ссылку").click()
            link = page.locator("[role=status] code").inner_text()
            viewer = open_page("viewer", link.removeprefix(origin))
            expect(viewer.get_by_role("heading", name="Орбита")).to_be_visible()
            expect(viewer.get_by_text("Создать пространство")).to_have_count(0)
            assert viewer.evaluate("document.documentElement.scrollWidth<=innerWidth")
            page.get_by_text("Открыть планы").click()
            page.get_by_label("Название плана").fill("Запуск")
            page.get_by_text("Создать план", exact=True).click()

            def add_node(label, name):
                page.get_by_text(label, exact=True).click()
                page.get_by_label("Новый элемент").fill(name)
                page.get_by_text("Добавить", exact=True).click()
                expect(
                    page.get_by_role("heading", name=name, exact=True)
                ).to_be_visible()

            add_node("＋ Подцель 1", "Пилот")
            add_node("＋ Задача 1", "Подготовка")
            add_node("Добавить мероприятие", "Встреча")
            add_node("Добавить веху", "Согласование")
            page.get_by_text("Даты и зависимости").click()
            page.get_by_label("Начало", exact=True).fill("2026-12-10")
            page.get_by_text("Сохранить даты").click()
            expect(page.get_by_text("2026-12-10 — …")).to_be_visible()
            other = page.context.new_page()
            other.set_default_timeout(4000)
            other.goto(origin)
            other.get_by_text("Открыть планы").click()
            other.get_by_text("Запуск", exact=True).click()
            other.get_by_role("button", name="Меню", exact=True).click()
            other.get_by_text("Диаграмма Ганта", exact=True).click()
            other.locator("button.line").click()
            other.get_by_text("Даты и зависимости").click()
            other.get_by_label("Начало", exact=True).fill("2026-12-11")
            other.get_by_text("Сохранить даты").click()
            expect(other.get_by_text("2026-12-11 — …")).to_be_visible()
            page.get_by_label("Начало", exact=True).fill("2026-12-12")
            page.get_by_text("Сохранить даты").click()
            expect(page.get_by_text("Ваша версия устарела")).to_be_visible()
            apply = page.get_by_text("Применить выбор")
            expect(apply).to_be_disabled()
            for radio in page.locator("dialog input[value=mine]").all():
                radio.check()
            apply.click()
            expect(page.get_by_text("2026-12-12 — …")).to_be_visible()
            page.get_by_text("Смета элемента").click()
            page.get_by_label("План, коп.").fill("432123")
            page.get_by_text("Сохранить затраты").click()
            expect(page.locator(".saved")).to_have_text("Сохранено")
            page.get_by_role("button", name="Меню", exact=True).click()
            page.get_by_text("Смета", exact=True).click()
            expect(page.locator("tfoot")).to_contain_text("321,23")
            other.get_by_text("Смета элемента").click()
            other.get_by_label("План, коп.").fill("55555")
            other.get_by_text("Сохранить затраты").click()
            expect(other.get_by_text("Ваша версия устарела")).to_be_visible()
            expect(other.get_by_text("Применить выбор")).to_be_disabled()
            expect(other.locator("dialog input:checked")).to_have_count(0)
            other.get_by_text("Загрузить текущую версию").click()
            expect(other.get_by_label("План, коп.")).to_have_value("432123")
            page.get_by_text("Версии и baseline", exact=True).click()
            page.get_by_label("Название версии").fill("Baseline A")
            page.get_by_text("Утвердить baseline", exact=True).click()
            expect(page.get_by_text("Текущий baseline", exact=False)).to_be_visible()
            expect(page.get_by_text("Baseline 4", exact=False)).to_be_visible()
            expect(page.locator(".presence")).to_contain_text("WebSocket")
            page.get_by_text("Обсудить план · 0").click()
            page.get_by_label("Комментарий", exact=True).fill("Первый комментарий")
            page.get_by_text("Отправить", exact=True).click()
            expect(page.get_by_text("Первый комментарий", exact=True)).to_be_visible()
            page.locator("dialog[open] input[type=file]").set_input_files(
                dict(name="image.png", mimeType="image/png", buffer=picture())
            )
            expect(page.locator("dialog[open] img")).to_be_visible()
            page.get_by_text("Ответить", exact=True).click()
            page.get_by_label("Комментарий", exact=True).fill("Ответ автора")
            page.get_by_text("Отправить", exact=True).click()
            expect(page.get_by_text("Ответ автора", exact=True)).to_be_visible()
            page.get_by_text("Закрыть", exact=True).click()
            viewer.evaluate(
                "void (window.WebSocket=class {constructor(){throw new Error('offline')}})"
            )
            viewer.get_by_text("Открыть планы").click()
            viewer.get_by_text("Запуск", exact=True).click()
            viewer.get_by_role("button", name="Меню", exact=True).click()
            expect(viewer.get_by_text("Диаграмма Ганта", exact=True)).to_be_visible()
            viewer.get_by_role("button", name="Закрыть меню").click()
            expect(viewer.get_by_text("Смета", exact=True)).to_have_count(0)
            assert viewer.evaluate("document.documentElement.scrollWidth<=innerWidth")
            expect(viewer.locator(".presence")).to_contain_text("SSE")
            viewer.get_by_text("Обсудить план · 2").click()
            expect(viewer.get_by_text("Ответ автора", exact=True)).to_be_visible()
            expect(viewer.locator("dialog[open] textarea")).to_have_count(0)
            viewer.get_by_text("Закрыть", exact=True).click()
            page.get_by_text("Обсудить план · 2").click()
            page.get_by_label("Комментарий", exact=True).fill("Проверка SSE")
            page.get_by_text("Отправить", exact=True).click()
            expect(viewer.get_by_text("Обсудить план · 3")).to_be_visible()
            browser.close()
    finally:
        server.should_exit = True
        thread.join(5)
        sock.close()


@pytest.mark.e2e
@pytest.mark.parametrize("scenario", ["execution", "ui4"])
def test_i5_browser(client, tmp_path, monkeypatch, scenario):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    """E2E-09 partial: MVP-3 first rejection, block, audited force, rework reset."""
    from test_i5 import fixture

    monkeypatch.setenv("FEATURE_DILTS", "false")
    a, u, p, s, t, x, m = fixture(client)
    if scenario == "ui4":
        from test_i2 import add, ok
        from test_i5 import enable, submit

        t2 = add(a, p, "task", s, 1)
        x2 = add(a, p, "activity", t2["id"], None)
        m2 = add(a, p, "milestone", x2["id"], None)
        risks = [
            ok(a.post(p + "/issues", json=dict(name=n, severity="high")))["id"]
            for n in ("Поставка", "Согласование")
        ]
        for mid, ids in [(m, risks[:1]), (m2["id"], risks[:1])]:
            ok(a.put(p + "/coverage", json=dict(version=1, milestone_id=mid, issue_ids=ids)))
        enable(a, p)
        submit(a, u, p, x)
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
            browser = pw.chromium.launch()

            def login(name):
                ctx = browser.new_context(
                    ignore_https_errors=True, viewport={"width": 1280, "height": 800}
                )
                ctx.add_cookies(
                    [dict(name="__Host-session", value=name, url=origin, secure=True)]
                )
                page = ctx.new_page()
                page.set_default_timeout(7000)
                page.on("dialog", lambda dialog: dialog.accept())
                page.goto(origin)
                page.get_by_text("Открыть планы").click()
                try:
                    page.locator('nav[aria-label="Планы"]').get_by_role(
                        "button", name="План", exact=True
                    ).click()
                except Exception:
                    print(page.locator("body").inner_text())
                    raise
                if scenario == "ui4":
                    return page
                page.get_by_role("button", name="Канбан", exact=True).click()
                return page

            admin = login("a")
            if scenario == "ui4":
                expect(admin.locator(".metrics")).to_be_visible()
                admin.screenshot(path=str(tmp_path / "overview.png"))
                admin.locator(".metric").filter(has_text="На приёмке").click()
                admin.locator(".detailrow").click()
                expect(admin.locator(".card-detail")).to_contain_text("Результат выполнен")
                admin.get_by_role("button", name="Задачи и проблемы").click()
                expect(admin.locator(".coverage td.shared")).to_have_count(2)
                admin.locator(".coverage .cellzero").first.click()
                admin.get_by_role("button", name="Связать", exact=True).click()
                expect(admin.locator(".coverage td.both")).to_have_count(1)
                expect(admin.locator(".coverage td.spread")).to_have_count(1)
                admin.screenshot(path=str(tmp_path / "matrix.png"))
                admin.locator(".both .markpill").click()
                expect(admin.locator(".editor h2")).to_have_text("milestone")
                admin.get_by_text("← Вернуться").click()
                admin.get_by_role("button", name="Диаграмма Ганта").click()
                expect(admin.locator(".gantt .pin")).to_have_count(1)
                reader = login("u")
                expect(reader.locator(".matrix")).to_be_visible()
                expect(reader.get_by_text("Обзор плана", exact=True)).to_have_count(0)
                expect(reader.get_by_text("Смета", exact=True)).to_have_count(0)
                reader.get_by_role("button", name="Задачи и проблемы").click()
                expect(reader.locator(".coverage td.both")).to_have_count(1)
                expect(reader.locator(".coverage .celladd")).to_have_count(0)
                reader.set_viewport_size({"width": 390, "height": 844})
                assert reader.evaluate("document.documentElement.scrollWidth<=innerWidth")
                browser.close()
                return
            admin.get_by_role("button", name="Включить Канбан").click()
            expect(admin.get_by_text("Реализация", exact=False).first).to_be_visible()
            worker = login("u")

            attempt = 0

            def submit():
                nonlocal attempt
                attempt += 1
                content = f"Выполнены все мероприятия, попытка {attempt}"
                worker.locator(".execution").get_by_role(
                    "button", name="Обновить", exact=True
                ).click()
                worker.get_by_role("button", name="Досрочно к отчёту").click()
                worker.get_by_role("button", name="Сдать отчёт", exact=True).click()
                worker.get_by_label("Текст отчёта").fill(content)
                worker.get_by_role("button", name="Сдать на приёмку").click()
                expect(worker.get_by_text(content, exact=True)).to_be_visible()

            submit()
            admin.get_by_role("button", name="← Пространства").click()
            admin.get_by_role("button", name="Очередь приёмки").click()
            admin.get_by_role("button", name="Открыть на доске").click()
            admin.get_by_role("button", name="Принять / отклонить").click()
            admin.get_by_label("Причина отказа").fill("Уточнить результат")
            admin.get_by_label("Сдвиг (дни)").fill("3")
            admin.get_by_role("button", name="Отклонить", exact=True).click()
            expect(admin.get_by_text("На доработке", exact=True)).to_be_visible()
            submit()
            admin.locator(".execution").get_by_role(
                "button", name="Обновить", exact=True
            ).click()
            admin.get_by_role("button", name="Принять / отклонить").click()
            admin.get_by_label("Причина отказа").fill("Повторная доработка")
            admin.get_by_label("Сдвиг (дни)").fill("2")
            admin.get_by_role("button", name="Отклонить", exact=True).click()
            expect(
                admin.get_by_role("heading", name="План заблокирован")
            ).to_be_visible()
            worker.goto(origin)
            worker.get_by_text("Открыть планы").click()
            worker.get_by_role("button", name="План заблокирован").click()
            expect(
                worker.get_by_role("heading", name="План заблокирован")
            ).to_be_visible()
            expect(
                worker.get_by_role("button", name="Принудительно разблокировать")
            ).to_have_count(0)
            admin.get_by_label("Причина", exact=True).fill("Решение администратора")
            admin.get_by_label("Сдвиг на (дни)").fill("2")
            admin.get_by_role("button", name="Принудительно разблокировать").click()
            expect(admin.get_by_text("На доработке", exact=True)).to_be_visible()
            browser.close()
    finally:
        server.should_exit = True
        thread.join(5)
        sock.close()


@pytest.mark.e2e
def test_i6_browser(client, tmp_path, monkeypatch):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    """E2E-09 browser: two Dilts attempts, anonymous pool, normal unblock."""
    from test_i6 import blocked

    monkeypatch.setenv("FEATURE_DILTS", "true")
    a, u, p, x, m = blocked(client)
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
            browser = pw.chromium.launch()

            def login(name):
                ctx = browser.new_context(
                    ignore_https_errors=True, viewport={"width": 1280, "height": 800}
                )
                ctx.add_cookies(
                    [dict(name="__Host-session", value=name, url=origin, secure=True)]
                )
                page = ctx.new_page()
                page.set_default_timeout(7000)
                page.on("dialog", lambda dialog: dialog.accept())
                page.goto(origin)
                page.get_by_text("Открыть планы").click()
                try:
                    page.locator('nav[aria-label="Планы"]').get_by_role(
                        "button", name="План заблокирован", exact=True
                    ).click()
                except Exception:
                    print(page.locator("body").inner_text())
                    raise
                return page

            admin = login("a")
            worker = login("u")

            def complete(page):
                expect(
                    page.get_by_role("heading", name="Пирамида Дилтса")
                ).to_be_visible()
                for i in range(6):
                    expect(
                        page.locator(".steps button[aria-current=step]")
                    ).to_contain_text(str(i + 1) + ".")
                    page.get_by_label("Ответ", exact=True).fill(
                        "Описание условий работы и вклада в проект. " * 4 + str(i)
                    )
                    if i < 5:
                        page.get_by_role("button", name="Далее", exact=True).click()
                page.locator(".dilts-wizard input[type=checkbox]").check()
                page.get_by_role("button", name="Отправить ответы").click()
                expect(
                    page.get_by_text("Ответы отправлены.", exact=False)
                ).to_be_visible()

            expect(
                admin.get_by_role("button", name="Разблокировать план", exact=True)
            ).to_have_count(0)
            for attempt in (1, 2):
                complete(admin)
                complete(worker)
                admin.get_by_role("button", name="Обновить состояние").click()
                expect(admin.get_by_text("Сессия решена", exact=False)).to_be_visible()
                admin.get_by_role("button", name="Обезличенные ответы").click()
                expect(admin.locator(".anonymous")).to_have_count(12)
                if attempt == 1:
                    admin.get_by_label("Комментарий к общему повтору").fill(
                        "Уточните общую цель"
                    )
                    admin.get_by_role("button", name="Назначить общий повтор").click()
                    expect(
                        admin.get_by_text("Попытка 2", exact=False).first
                    ).to_be_visible()
                    worker.get_by_role("button", name="Обновить состояние").click()
                    expect(
                        worker.get_by_text("Попытка 2", exact=False).first
                    ).to_be_visible()
            admin.get_by_label("Причина", exact=True).fill("Согласованное решение")
            admin.get_by_label("Сдвиг на (дни)").fill("2")
            admin.get_by_role("button", name="Разблокировать план", exact=True).click()
            admin.get_by_role("button", name="Канбан", exact=True).click()
            expect(admin.get_by_text("На доработке", exact=True)).to_be_visible()
            browser.close()
    finally:
        server.should_exit = True
        thread.join(5)
        sock.close()


@pytest.mark.e2e
def test_telegram_code_browser(tmp_path, monkeypatch):
    from app import inbox, telegram

    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr(inbox, "bot_name", "test_bot")
    # Keep Telegram offline. Install a fake token only after lifespan starts.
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
            browser = pw.chromium.launch()

            def login(name):
                ctx = browser.new_context(
                    ignore_https_errors=True, viewport={"width": 1280, "height": 800}
                )
                ctx.add_cookies(
                    [dict(name="__Host-session", value=name, url=origin, secure=True)]
                )
                page = ctx.new_page()
                page.set_default_timeout(7000)
                page.on("dialog", lambda dialog: dialog.accept())
                page.goto(origin)
                return page

            monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fixture")
            page = login("a")
            page.get_by_role("button", name="Уведомления").click()
            page.get_by_text("Каналы и Telegram").click()
            page.get_by_role("button", name="Подключить Telegram", exact=True).click()
            field = page.get_by_label("Одноразовый код Telegram")
            raw = field.input_value()
            assert len(raw) == 43
            assert telegram.bind(
                {
                    "chat": {"type": "private", "id": 123},
                    "from": {"id": 123, "is_bot": False},
                    "text": raw,
                }
            )
            expect(page.get_by_text("Telegram подключён", exact=True)).to_be_visible(
                timeout=9000
            )
            expect(field).to_have_count(0)
            page.get_by_role("button", name="Отключить Telegram").click()
            expect(
                page.get_by_text("Telegram не подключён", exact=True)
            ).to_be_visible()
            browser.close()
    finally:
        server.should_exit = True
        thread.join(5)
        sock.close()

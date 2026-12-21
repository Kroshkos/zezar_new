"""UI-5: regression for the 11 observations of 21 December 2026."""

import os
from pathlib import Path

import pytest
from playwright.sync_api import expect
from test_i2 import ok
from test_i5 import enable, fixture
from test_i6 import blocked
from test_ui4 import browser_login as login_fixture

from app.db import engine
from app.schema_001 import account, tenant, ws
from app.schema_002 import item, plan

browser_login = login_fixture


def snap(page, key):
    if os.getenv("UI5_SHOTS"):
        page.screenshot(path=str(Path(os.environ["UI5_SHOTS"]) / (key + ".png")))


def btn(page, name):
    return page.get_by_role("button", name=name, exact=True)


def openplan(page):
    btn(page, "Открыть планы").click()
    page.locator('nav[aria-label="Планы"] button').first.click()


def seed(client):
    a, u, p, s, t, x, m = fixture(client)
    with engine.begin() as db:
        db.execute(
            tenant.update().where(tenant.c.id == "a").values(name="Студия «Орбита»")
        )
        db.execute(ws.update().where(ws.c.id == "a").values(name="Развитие продукта"))
        db.execute(
            plan.update().values(
                name="Открытие учебного центра", goal="Запустить первую учебную группу"
            )
        )
        for id, n in [("a", "Мария Волкова"), ("u", "Олег Власов")]:
            db.execute(
                account.update().where(account.c.id == id).values(display_name=n)
            )
        for id, n in [
            (s, "Подготовить учебный класс"),
            (t, "Закупить оборудование"),
            (x, "Согласовать поставку проекторов"),
            (m, "Договор подписан"),
        ]:
            db.execute(item.update().where(item.c.id == id).values(name=n))
    ok(a.post(p + "/issues", json=dict(name="Задержка поставки", severity="high")))
    enable(a, p)
    return a, u, p


def mobile(page, width=390):
    page.set_viewport_size(dict(width=width, height=844))


@pytest.mark.e2e
def test_dilts_leave(client, browser_login, monkeypatch):
    monkeypatch.setenv("FEATURE_DILTS", "true")
    blocked(client)
    page = browser_login("u", start=True)
    mobile(page)
    openplan(page)
    field = page.get_by_label("Ответ", exact=True)
    value = "Работаю в учебном классе, где группа проверяет экран перед открытием."
    field.fill(value)
    page.get_by_text("Черновик сохранён").wait_for()
    value += " Дополнение к черновику."
    field.fill(value)
    btn(page, "← Все планы").click()
    page.locator('nav[aria-label="Планы"] button').first.click()
    expect(field).to_have_value(value)
    expect(page.locator("#projectnav button")).to_have_count(0)
    field.evaluate("el=>el.scrollIntoView({block:'center'})")
    snap(page, "dilts")
    page.route(
        "**/dilts/my/levels/*",
        lambda route: route.fulfill(
            status=503, json={"message": "Запись временно недоступна"}
        ),
    )
    field.fill(value + " Тест ошибки.")
    btn(page, "← Все планы").click()
    expect(page.get_by_text("Запись временно недоступна")).to_be_visible()
    expect(field).to_have_value(value + " Тест ошибки.")


@pytest.mark.e2e
def test_edit_sections(client, browser_login):
    seed(client)
    page = browser_login("a", start=True)
    openplan(page)
    btn(page, "Дерево целей").click()
    page.locator(".tile").filter(has_text="Подготовить").first.click()
    page.locator(".tile").filter(has_text="Закупить").first.click()
    mobile(page)
    value = "Закупить оборудование и мебель"
    field = page.get_by_label("Название элемента")
    field.fill(value)
    btn(page, "Сохранить статус").click()
    expect(page.locator(".saved")).to_have_text("Статус сохранён")
    expect(field).to_have_value(value)
    expect(page.locator(".field-marker").first).not_to_be_visible()
    page.locator(".editor").evaluate("el=>el.scrollIntoView()")
    snap(page, "editor")
    btn(page, "Сохранить название").click()
    expect(page.locator(".editor h2")).to_have_text(value)
    expect(page.locator(".unsaved")).to_have_count(0)


@pytest.mark.e2e
def test_report_guard(client, browser_login):
    seed(client)
    prompts = []

    def cancel(d):
        prompts.append(d.message)
        d.dismiss()

    page = browser_login("u", start=True, handle=cancel)
    mobile(page)
    openplan(page)
    page.locator(".matrix").wait_for()
    btn(page, "Меню").click()
    btn(page, "Мои мероприятия").click()
    page.locator(".listing").filter(has_text="проекторов").click()
    advance = page.locator(".card-detail").get_by_text("Досрочно к отчёту")
    expect(advance).to_be_in_viewport()
    snap(page, "card")
    advance.click()
    text = page.get_by_label("Текст отчёта")
    expect(text).to_be_focused()
    text.fill("Согласованы сроки поставки оборудования")
    btn(page, "Закрыть карточку").click()
    btn(page, "← Все планы").click()
    expect(text).to_have_value("Согласованы сроки поставки оборудования")
    assert len(prompts) == 2 and all("Отбросить" in d for d in prompts)
    btn(page, "Сдать на приёмку").click()
    expect(page.locator(".report")).to_contain_text("Согласованы сроки")


@pytest.mark.e2e
def test_navigation(client, browser_login):
    seed(client)
    page = browser_login("a", start=True)
    mobile(page)
    btn(page, "Открыть планы").click()
    page.locator('nav[aria-label="Планы"] button').first.wait_for()
    snap(page, "plans")
    page.locator('nav[aria-label="Планы"] button').first.click()
    page.locator(".metrics").wait_for()
    btn(page, "Меню").click()
    expect(btn(page, "Обзор плана")).to_be_focused()
    page.keyboard.press("Tab")
    assert page.evaluate("!!document.activeElement.closest('aside')")
    page.keyboard.press("Escape")
    expect(btn(page, "Меню")).to_be_focused()
    btn(page, "Меню").click()
    btn(page, "Диаграмма Ганта").click()
    page.locator(".gantt").wait_for()
    url = page.url
    page.go_back()
    expect(page.locator(".metrics")).to_be_visible()
    page.go_forward()
    expect(page.locator(".gantt")).to_be_visible()
    page.reload()
    expect(page.locator(".gantt")).to_be_visible()
    assert page.url == url


@pytest.mark.e2e
def test_actions(client, browser_login):
    seed(client)
    page = browser_login("a", start=True, handle=lambda dialog: dialog.dismiss())
    btn(page, "В архив").click()
    expect(btn(page, "В архив")).to_be_visible()
    openplan(page)
    btn(page, "Задачи и проблемы").click()
    page.locator(".cellzero").click()
    btn(page, "Связать").click()
    expect(page.locator(".markpill")).to_be_visible()
    btn(page, "Диаграмма Ганта").click()
    expect(page.locator(".saved")).to_be_empty()
    mobile(page, 320)
    page.locator(".bell>button").click()
    page.get_by_text("Каналы и Telegram").click()
    page.locator(".channels").wait_for()
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    snap(page, "telegram")
    page.keyboard.press("Escape")
    expect(page.locator(".bell>button")).to_be_focused()
    expect(page.locator(".bell>section")).to_have_count(0)


@pytest.mark.e2e
def test_parallel_change_after_refresh(client, browser_login):
    """D13, D37. Reload must not silently adopt a conflicting version."""
    a, _, p = seed(client)
    page = browser_login("a", start=True)
    openplan(page)
    btn(page, "Дерево целей").click()
    page.locator(".tile").filter(has_text="Подготовить").first.click()
    page.locator(".tile").filter(has_text="Закупить").first.click()
    field = page.get_by_label("Название элемента")
    field.fill("Локальная правка")
    task = next(x for x in ok(a.get(p))["items"] if x["kind"] == "task")
    ok(
        a.patch(
            p + "/items/" + task["id"],
            json=dict(version=task["version"], name="Параллельная правка"),
        )
    )
    btn(page, "Есть изменения · обновить план").click()
    expect(page.locator(".editor h2")).to_have_text("Параллельная правка")
    expect(field).to_have_value("Локальная правка")
    with page.expect_response(
        lambda r: r.request.method == "PATCH" and r.url.endswith(task["id"])
    ) as response:
        btn(page, "Сохранить название").click()
    assert response.value.status == 409
    expect(btn(page, "Применить выбор")).to_be_disabled()
    expect(page.locator("dialog[open]")).to_contain_text("Локальная правка")
    expect(page.locator("dialog[open]")).to_contain_text("Параллельная правка")
    btn(page, "Загрузить текущую версию").click()
    expect(field).to_have_value("Параллельная правка")


@pytest.mark.e2e
def test_history_acl(client, browser_login):
    """D23, D27. A copied section link does not transfer permissions."""
    seed(client)
    manager = browser_login("a", start=True)
    openplan(manager)
    btn(manager, "Смета").click()
    manager.locator("tfoot").wait_for()
    url = manager.url
    reader = browser_login("u", start=True)
    requests = []
    reader.on("request", lambda r: requests.append(r.url))
    reader.goto(url)
    expect(reader.locator(".matrix")).to_be_visible()
    expect(reader.locator("tfoot")).to_have_count(0)
    expect(btn(reader, "Смета")).to_have_count(0)
    assert not any("/budget" in x for x in requests)

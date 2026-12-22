"""Browser acceptance for persistent navigation, registry and purchase editor."""

import pytest
from playwright.sync_api import expect
from sqlalchemy import text
from test_harada_clean import model as model
from test_i2 import add
from test_ui4 import browser_login as browser_login

from app.db import engine


@pytest.mark.e2e
def test_portfolio_drawer_and_procurement(model, browser_login):
    op, a, u, b, root, d1, p1, p2, t1, t2, link, other, *_ = model
    add(
        u,
        "plans/" + link["plan_id"],
        "activity",
        link["item_id"],
        None,
        assignee_id="b",
    )
    with engine.begin() as db:
        db.execute(text("UPDATE deployment_edition SET name='harada-clean'"))
    page = browser_login("u", start=True)
    menu = page.get_by_role("navigation", name="Основное меню")
    expect(menu.get_by_role("button", name="Диаграмма Ганта")).to_be_visible()
    menu.get_by_role("button", name="Мероприятия и вехи").click()
    expect(page.locator(".portfolio-grid")).to_contain_text("Task nine")
    expect(page.locator(".portfolio-grid")).not_to_contain_text("Secret project B")
    page.get_by_role("button", name="Развернуть всё").click()
    row = page.locator(".portfolio-task").filter(has_text="Task nine")
    row.get_by_role("button", name="＋ Мероприятие").click()
    drawer = page.get_by_role("dialog", name="Редактор исполнения")
    expect(drawer).to_be_visible()
    drawer.get_by_label("Новый элемент").fill("Закупить оборудование")
    drawer.get_by_role("button", name="Добавить", exact=True).click()
    drawer.get_by_role("button", name="＋ Добавить закупку").click()
    drawer.get_by_label("Что покупаем").fill("Проектор")
    drawer.get_by_label("Стоимость, ₽").fill("1250.50")
    drawer.get_by_role("button", name="Сохранить затраты").click()
    expect(drawer.get_by_text("Сохранено", exact=True)).to_be_visible()
    drawer.get_by_role("button", name="Закрыть редактор").click()
    expect(page.locator(".portfolio-grid")).to_contain_text("Проектор")
    page.get_by_role("button", name="Свернуть всё").click()
    expect(page.locator(".portfolio-grid")).not_to_contain_text("Проектор")


@pytest.mark.e2e
def test_all_sections_default_to_map_and_filter(model, browser_login):
    from test_i2 import ok
    from test_i5 import day, enable

    op, a, u, b, root, d1, p1, p2, t1, t2, link, other, *_ = model
    for l in (link, other):
        url = "plans/" + l["plan_id"]
        add(
            a,
            url,
            "activity",
            l["item_id"],
            None,
            start=day(-2),
            end=day(4),
            cost_plan=1200,
            assignee_id="a",
        )
        ok(a.post(url + "/issues", json={"name": "Potential risk", "severity": "high"}))
        enable(a, url)
    page = browser_login("a", start=True)
    menu = page.get_by_role("navigation", name="Основное меню")
    for title in (
        "Мероприятия и вехи",
        "Канбан",
        "Задачи и проблемы",
        "Диаграмма Ганта",
        "Риски",
        "Смета",
        "Команда",
        "Мои мероприятия",
    ):
        menu.get_by_role("button", name=title, exact=True).click()
        portfolio = page.locator(".portfolio")
        expect(portfolio.get_by_text("Вся доступная карта", exact=True)).to_be_visible()
        expect(portfolio.get_by_label("Проект", exact=True)).to_contain_text(
            "Secret project B"
        )
        portfolio.get_by_label("Направление", exact=True).select_option(d1)
        expect(portfolio.get_by_label("Проект", exact=True)).not_to_contain_text(
            "Secret project B"
        )
        expect(
            portfolio.get_by_text("Выбранная ветвь карты", exact=True)
        ).to_be_visible()
        portfolio.get_by_role("button", name="Вся карта", exact=True).click()
        expect(portfolio.get_by_label("Проект", exact=True)).to_contain_text(
            "Secret project B"
        )

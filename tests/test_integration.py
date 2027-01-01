from datetime import date, datetime, timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.bvk_vodomer import client as c
from custom_components.bvk_vodomer.const import DOMAIN, SCAN_INTERVAL
from custom_components.bvk_vodomer.stats import (
    async_store_consumption,
    async_store_costs,
    months_to_fetch,
    price_on,
)

STAT = "bvk_vodomer:spotreba_1234567"
CREDS = {"username": "a@example.com", "password": "heslo"}


@pytest.fixture(autouse=True)
async def _time(hass, freezer: FrozenDateTimeFactory):
    await hass.config.async_set_time_zone("Europe/Prague")
    freezer.move_to("2027-01-01 15:00:00+00:00")


async def setup(hass, data=CREDS):
    entry = MockConfigEntry(domain=DOMAIN, data=data, unique_id="a@example.com")
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def tick(hass, freezer):
    freezer.tick(SCAN_INTERVAL + timedelta(minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def sums(hass, stat=STAT):
    await async_wait_recording_done(hass)
    rows = await get_instance(hass).async_add_executor_job(
        statistics_during_period, hass, dt_util.utc_from_timestamp(0), None, {stat}, "hour",
        None, {"sum"})
    return {dt_util.as_local(dt_util.utc_from_timestamp(r["start"])).isoformat()[:16]: r["sum"]
            for r in rows.get(stat, [])}


def utc(*args):
    return dt_util.as_utc(datetime(*args, tzinfo=dt_util.get_default_time_zone()))


async def test_months(hass):
    today = date(2027, 1, 1)
    assert months_to_fetch(today, [utc(2026, 12, 31, 12)]) == [(2026, 12), (2027, 1)]
    assert months_to_fetch(today, [utc(2027, 1, 1, 6)]) == [(2026, 12), (2027, 1)]
    assert months_to_fetch(today, [utc(2026, 10, 5, 6)])[0] == (2026, 10)
    assert len(months_to_fetch(today, [])) == 48
    assert months_to_fetch(today, [utc(2015, 1, 1, 6)])[0] == (2023, 2)
    # jen půlnoci (i letní čas) = historie ze starší verze
    assert len(months_to_fetch(today, [utc(2026, 7, 1), utc(2026, 12, 31)])) == 48


def test_curve_units_and_foreign_month(portal):
    portal.days = {date(2026, 12, 1): [1268, 5]}
    for unit in ("l", "m³"):
        portal.unit = unit
        text = portal.fetch("?Affichage=CourbeMois&Annee=2026&Mois=12")[1]
        assert c.parse_curve(text, 2026, 12) == {
            datetime(2026, 12, 1): 1268, datetime(2026, 12, 1, 6): 5}
        # portál může místo neexistujícího měsíce vrátit jiný
        assert c.parse_curve(text, 2020, 1) == {}
    portal.unit = "gal"
    with pytest.raises(c.BvkError):
        c.parse_curve(portal.fetch("?Affichage=CourbeMois&Annee=2026&Mois=12")[1], 2026, 12)


async def test_sensors_and_statistics(hass, portal, freezer):
    portal.days = {
        date(2026, 7, 1): [100], date(2026, 12, 30): [67, 214, 346, 195],
        date(2026, 12, 31): [43, 104, 249]}
    entry = await setup(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert len(portal.months) == 48

    def value(key):
        from homeassistant.helpers import entity_registry as er
        return hass.states.get(er.async_get(hass).async_get_entity_id(
            "sensor", DOMAIN, f"1234567_{key}"))

    assert float(value("total").state) == 123.456
    assert value("last_reading").state == "2026-12-31T21:29:00+00:00"
    assert float(value("last_day").state) == 396
    assert value("last_day").attributes["date"] == "2026-12-31"
    assert float(value("this_month").state) == 0
    assert float(value("previous_month").state) == 1.218
    assert await sums(hass) == {
        "2026-07-01T00:00": 0.1,
        "2026-12-30T00:00": 0.167, "2026-12-30T06:00": 0.381,
        "2026-12-30T12:00": 0.727, "2026-12-30T18:00": 0.922,
        "2026-12-31T00:00": 0.965, "2026-12-31T06:00": 1.069, "2026-12-31T12:00": 1.318}

    # portál doplní poslední úsek a nový den; 30. 12. vypadne -> zůstane uložený
    portal.months.clear()
    portal.days = {date(2026, 12, 31): [43, 104, 249, 4], date(2027, 1, 1): [50]}
    await tick(hass, freezer)
    assert portal.months == [(2026, 12), (2027, 1)]
    assert await sums(hass) == {
        "2026-07-01T00:00": 0.1,
        "2026-12-30T00:00": 0.167, "2026-12-30T06:00": 0.381,
        "2026-12-30T12:00": 0.727, "2026-12-30T18:00": 0.922,
        "2026-12-31T00:00": 0.965, "2026-12-31T06:00": 1.069, "2026-12-31T12:00": 1.318,
        "2026-12-31T18:00": 1.322, "2027-01-01T00:00": 1.372}
    assert float(value("this_month").state) == 0.05

    portal.down = True
    await tick(hass, freezer)
    assert value("total").state == "unavailable"
    portal.down = False
    await tick(hass, freezer)
    assert float(value("total").state) == 123.456
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_bad_password_at_start_is_tried_once(hass, portal, freezer):
    entry = await setup(hass, {**CREDS, "password": "spatne"})
    assert entry.state is ConfigEntryState.SETUP_ERROR
    await tick(hass, freezer)
    assert portal.logins == 1

    flow = hass.config_entries.flow.async_progress()[0]
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {"password": "heslo"})
    await hass.async_block_till_done()
    assert result["reason"] == "reauth_successful"
    assert entry.state is ConfigEntryState.LOADED


async def test_password_change_stops_after_two(hass, portal, freezer):
    await setup(hass)
    portal.password = "nove"
    for _ in range(4):
        await tick(hass, freezer)
    assert portal.logins == 3  # start + dva pokusy
    assert len(hass.config_entries.flow.async_progress()) == 1


async def test_flow(hass, portal):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**CREDS, "password": "spatne"})
    assert result["errors"] == {"base": "invalid_auth"}
    portal.down = True
    result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDS)
    assert result["errors"] == {"base": "cannot_connect"}
    portal.down = False
    result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDS)
    await hass.async_block_till_done()
    assert result["type"] == "create_entry"


async def test_secrets_not_logged(hass, portal, caplog):
    caplog.set_level("DEBUG")
    portal.days = {date(2026, 12, 31): [396]}
    await setup(hass)
    assert "TAJNE" not in caplog.text
    assert "heslo" not in caplog.text


def test_price_on():
    prices = {"2026-01-01": 100.0, "2027-01-01": 120.0}
    assert price_on(prices, date(2025, 5, 1)) == 100
    assert price_on(prices, date(2026, 12, 31)) == 100
    assert price_on(prices, date(2027, 1, 1)) == 120


async def options(hass, entry, step, *answers):
    """Projde nastavení cen; první krok je nabídka, pokud už nějaká cena existuje."""
    flow = hass.config_entries.options
    result = await flow.async_init(entry.entry_id)
    if entry.options.get("prices"):
        assert result["type"] == "menu"
        result = await flow.async_configure(result["flow_id"], {"next_step_id": step})
    for answer in answers:
        assert result["type"] == "form"
        result = await flow.async_configure(result["flow_id"], answer)
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()


async def set_price(hass, entry, price, valid_from):
    await options(hass, entry, "add", {"price": price, "valid_from": valid_from})


async def test_price_list(hass, portal):
    entry = await setup(hass)
    await set_price(hass, entry, 110.18, "2026-01-01")
    await set_price(hass, entry, 121.68, "2027-01-01")
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["description_placeholders"]["prices"] == (
        "- 1. 1. 2027: 121,68 EUR/m³\n- 1. 1. 2026: 110,18 EUR/m³")
    hass.config_entries.options.async_abort(result["flow_id"])

    # změna data nesmí nechat původní záznam
    await options(hass, entry, "edit", {"price": "2027-01-01"},
                  {"price": 125, "valid_from": "2027-04-01"})
    assert entry.options == {"prices": {"2026-01-01": 110.18, "2027-04-01": 125}}
    await options(hass, entry, "delete", {"prices": ["2026-01-01"]})
    assert entry.options == {"prices": {"2027-04-01": 125}}
    await options(hass, entry, "delete", {"prices": ["2027-04-01"]})
    assert entry.state is ConfigEntryState.LOADED
    await set_price(hass, entry, 100, "2026-01-01")
    assert entry.options == {"prices": {"2026-01-01": 100}}


async def test_costs(hass, portal, freezer):
    cost = "bvk_vodomer:naklady_1234567"
    portal.days = {date(2026, 7, 1): [1000], date(2026, 12, 31): [500]}
    entry = await setup(hass)
    assert await sums(hass, cost) == {}  # bez ceny žádné náklady

    await set_price(hass, entry, 100, "2026-01-01")
    assert await sums(hass, cost) == {"2026-07-01T00:00": 100, "2026-12-31T00:00": 150}

    # zdražení nesmí změnit starší dny
    await set_price(hass, entry, 120, "2027-01-01")
    assert entry.options == {"prices": {"2026-01-01": 100, "2027-01-01": 120}}
    portal.days[date(2027, 1, 1)] = [1000]
    await tick(hass, freezer)
    assert await sums(hass, cost) == {
        "2026-07-01T00:00": 100, "2026-12-31T00:00": 150, "2027-01-01T00:00": 270}

    # oprava staré ceny přepočítá i navazující součty
    await set_price(hass, entry, 200, "2026-01-01")
    assert await sums(hass, cost) == {
        "2026-07-01T00:00": 200, "2026-12-31T00:00": 300, "2027-01-01T00:00": 420}


async def test_upgrade_splits_daily_history(hass, portal, freezer):
    """Přechod z 0.3: celé dny na půlnoci se rozdělí a součty i náklady zůstanou."""
    await hass.config.async_set_time_zone("Europe/Prague")
    days = {date(2024, 7, 1): [10, 20, 30, 40], date(2026, 12, 31): [43, 104, 249]}
    daily = {utc(d.year, d.month, d.day): sum(v) for d, v in days.items()}
    old = async_store_consumption(hass, "1234567", {}, daily)
    async_store_costs(hass, "1234567", {}, old, {"2023-01-01": 100})
    assert await sums(hass) == {"2024-07-01T00:00": 0.1, "2026-12-31T00:00": 0.496}

    portal.days = days
    entry = MockConfigEntry(domain=DOMAIN, data=CREDS, options={"prices": {"2023-01-01": 100}})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    expected = {
        "2024-07-01T00:00": 0.01, "2024-07-01T06:00": 0.03,
        "2024-07-01T12:00": 0.06, "2024-07-01T18:00": 0.1,
        "2026-12-31T00:00": 0.143, "2026-12-31T06:00": 0.247, "2026-12-31T12:00": 0.496}
    assert await sums(hass) == expected
    costs = await sums(hass, "bvk_vodomer:naklady_1234567")
    assert costs == pytest.approx({k: v * 100 for k, v in expected.items()})

    portal.months.clear()
    await tick(hass, freezer)
    assert portal.months == [(2026, 12), (2027, 1)]  # podruhé už jen poslední měsíce

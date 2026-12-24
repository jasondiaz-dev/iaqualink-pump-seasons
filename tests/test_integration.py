import asyncio

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.iaqualink_pumps.const import DOMAIN
from custom_components.iaqualink_pumps.diagnostics import async_get_config_entry_diagnostics

from .fake_portal import EMAIL, LINK, PASSWORD, SERIAL

NOW = {"1": {"normal": 3400, "freeze": 2500}, "3": {"normal": 3400, "freeze": 1200}}
WINTER = {"filter_normal": 1750, "filter_freeze": 1750, "falls_normal": 1125, "falls_freeze": 1125}
PUMPS = [
    {"number": 1, "role": "filter", "home_button": 0, "name": "Filter Pump", "slot": 1},
    {"number": 3, "role": "aux", "home_button": 4, "name": "Waterfall", "slot": 1},
]


@pytest.fixture
async def entry(hass, portal):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Pool",
        data={
            "email": EMAIL,
            "password": PASSWORD,
            "serial": SERIAL,
            "pumps": PUMPS,
            "speeds": NOW,
            "season": "summer",
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    yield entry
    if entry.state.recoverable:
        await hass.config_entries.async_unload(entry.entry_id)


def eid(hass, entry, key):
    for item in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        if item.unique_id == f"{entry.entry_id}_{key}":
            return item.entity_id
    raise AssertionError(f"no entity {key}")


def state(hass, entry, key):
    return hass.states.get(eid(hass, entry, key))


async def press(hass, entry, key):
    await hass.services.async_call(
        "button", "press", {"entity_id": eid(hass, entry, key)}, blocking=True
    )


async def set_number(hass, entry, key, value):
    await hass.services.async_call(
        "number", "set_value", {"entity_id": eid(hass, entry, key), "value": value}, blocking=True
    )


async def set_winter(hass, entry):
    for key, value in {
        "winter_1_normal": 1750,
        "winter_1_freeze": 1750,
        "winter_3_normal": 1125,
        "winter_3_freeze": 1125,
    }.items():
        await set_number(hass, entry, key, value)


async def finish(hass, entry):
    if task := entry.runtime_data.job_task:
        await asyncio.wait_for(asyncio.shield(task), 20)
    await hass.async_block_till_done()


async def test_starts_with_the_chosen_season_and_pumps_off(hass, entry):
    assert state(hass, entry, "season").state == "summer"
    assert state(hass, entry, "1_rpm").state == "0"
    assert state(hass, entry, "3_watts").state == "0"
    assert state(hass, entry, "mismatch").state == "off"


async def test_switch_to_winter(hass, entry, controller):
    await set_winter(hass, entry)
    await press(hass, entry, "switch_winter")
    await finish(hass, entry)
    assert state(hass, entry, "season").state == "winter"
    assert (controller.pumps[1].slots[0], controller.pumps[1].freeze) == (1750, 1750)
    assert (controller.pumps[3].slots[0], controller.pumps[3].freeze) == (1125, 1125)
    note = next(iter(hass.data["persistent_notification"].values()))
    assert "winter" in note["message"].lower()


async def test_editing_a_speed_sends_nothing(hass, entry, controller):
    sent = len(controller.log)
    await set_number(hass, entry, "winter_1_normal", 1750)
    assert len(controller.log) == sent
    assert state(hass, entry, "winter_1_normal").state == "1750"
    assert state(hass, entry, "summer_1_normal").state == "3400"


async def test_edited_speeds_survive_a_reload(hass, entry):
    await set_number(hass, entry, "winter_1_normal", 1750)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, entry, "winter_1_normal").state == "1750"


async def test_second_press_is_refused_and_polls_are_skipped(hass, entry, controller):
    await set_winter(hass, entry)
    await press(hass, entry, "switch_winter")
    with pytest.raises(HomeAssistantError, match="already"):
        await press(hass, entry, "switch_summer")
    with pytest.raises(HomeAssistantError, match="already"):
        await press(hass, entry, "check")
    await entry.runtime_data.async_refresh()
    await finish(hass, entry)
    assert state(hass, entry, "season").state == "winter"


async def test_failure_after_a_save_is_unfinished_even_after_a_reload(hass, entry, controller):
    await set_winter(hass, entry)

    def cut(sent):
        if len(controller.saves()) == 2:
            controller.drop()
            return False

    controller.before_send = cut
    await press(hass, entry, "switch_winter")
    await finish(hass, entry)
    assert state(hass, entry, "season").state == "unfinished"
    note = next(iter(hass.data["persistent_notification"].values()))["message"]
    assert "Filter Pump normal 1750" in note and "Waterfall normal 3400" in note
    controller.before_send = None
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, entry, "season").state == "unfinished"
    # a check that finds neither season complete leaves it unfinished
    await press(hass, entry, "check")
    await finish(hass, entry)
    assert state(hass, entry, "season").state == "unfinished"
    # pressing again completes it
    await press(hass, entry, "switch_winter")
    await finish(hass, entry)
    assert state(hass, entry, "season").state == "winter"


async def test_failure_before_any_save_keeps_the_season(hass, entry, controller):
    await set_winter(hass, entry)
    controller.freeze = True
    await press(hass, entry, "switch_winter")
    await finish(hass, entry)
    assert state(hass, entry, "season").state == "summer"
    assert controller.saves() == []


async def test_unload_during_a_switch_leaves_it_unfinished(hass, entry, controller):
    await set_winter(hass, entry)
    reached = asyncio.Event()

    def stall(sent):
        if controller.saves():
            reached.set()
            return False

    controller.before_send = stall
    await press(hass, entry, "switch_winter")
    await asyncio.wait_for(reached.wait(), 20)
    controller.before_send = None
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, entry, "season").state == "unfinished"


def notes(hass):
    return " ".join(n["message"] for n in hass.data["persistent_notification"].values())


async def test_reload_after_a_pump_was_turned_off_says_so(hass, entry, controller):
    await set_winter(hass, entry)
    controller.running = {1}
    reached = asyncio.Event()

    def stall(sent):
        if controller.toggles() and sent.screen != 1:
            reached.set()
            return False

    controller.before_send = stall
    await press(hass, entry, "switch_winter")
    await asyncio.wait_for(reached.wait(), 20)
    assert controller.saves() == [] and controller.running == set()
    controller.before_send = None
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state(hass, entry, "season").state == "unfinished"
    assert "Filter Pump may be off" in notes(hass)


async def test_an_unexpected_error_is_still_reported(hass, entry, monkeypatch):
    from custom_components.iaqualink_pumps import coordinator as module

    async def broken(*args):
        raise KeyError("surprise")

    monkeypatch.setattr(module, "read_speeds", broken)
    await press(hass, entry, "check")
    await finish(hass, entry)
    assert "unexpected" in notes(hass).lower()


async def test_check_settles_an_interrupted_switch_to_the_season_it_was_for(
    hass, entry, controller
):
    """Both seasons hold the same speeds right after setup."""
    entry.runtime_data.saved.update(unfinished=True, target="summer")
    await press(hass, entry, "check")
    await finish(hass, entry)
    assert state(hass, entry, "season").state == "summer"


async def test_starting_up_does_not_wait_for_the_portal(hass, portal, controller, entry):
    controller.before_send = lambda sent: False  # the controller never answers
    await hass.config_entries.async_unload(entry.entry_id)
    async with asyncio.timeout(2):
        assert await hass.config_entries.async_setup(entry.entry_id)
    assert state(hass, entry, "season").state == "summer"
    assert state(hass, entry, "1_rpm").state == "unavailable"


async def test_check_reports_differences(hass, entry, controller):
    controller.pumps[1].slots[0] = 2000
    await press(hass, entry, "check")
    await finish(hass, entry)
    problem = state(hass, entry, "mismatch")
    assert problem.state == "on"
    assert problem.attributes["differences"] == ["Filter Pump normal: expected 3400, found 2000"]
    controller.pumps[1].slots[0] = 3400
    await press(hass, entry, "check")
    await finish(hass, entry)
    assert state(hass, entry, "mismatch").state == "off"
    assert controller.saves() == [] and controller.toggles() == []


async def test_running_pumps_show_rpm_and_watts(hass, entry, controller):
    controller.running = {1}
    controller.pumps[1].slots[0] = 1800
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert state(hass, entry, "1_rpm").state == "1800"
    assert state(hass, entry, "1_watts").state == "300"
    assert state(hass, entry, "3_rpm").state == "0"


async def test_portal_outage_keeps_the_season_visible(hass, entry, portal, controller):
    controller.before_send = lambda sent: controller.drop() or False
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert state(hass, entry, "season").state == "summer"
    assert state(hass, entry, "1_rpm").state == "unavailable"


async def test_refused_password_starts_reauth(hass, entry, portal):
    portal.expire_token()
    hass.config_entries.async_update_entry(entry, data={**entry.data, "password": "changed"})
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["source"] for f in flows] == ["reauth"]


async def test_diagnostics_hold_no_secrets(hass, entry):
    text = str(await async_get_config_entry_diagnostics(hass, entry))
    assert "Filter Pump" in text
    for secret in (EMAIL, PASSWORD, SERIAL, LINK, "TOKEN-SECRET"):
        assert secret not in text


async def test_unload_mid_switch_leaves_no_open_stream(hass, entry, portal, controller):
    await set_winter(hass, entry)
    await press(hass, entry, "switch_winter")
    async with asyncio.timeout(10):
        while not portal.streams:
            await asyncio.sleep(0.01)
    assert await hass.config_entries.async_unload(entry.entry_id)
    async with asyncio.timeout(5):
        while portal.streams:
            await asyncio.sleep(0.01)

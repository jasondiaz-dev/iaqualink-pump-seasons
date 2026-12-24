import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.iaqualink_pumps.const import DOMAIN

from .fake_controller import FakePump
from .fake_portal import EMAIL, LINK, PASSWORD, SERIAL

LOGIN = {"email": EMAIL, "password": PASSWORD}


async def start(hass, data=LOGIN):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert flow["type"] is FlowResultType.FORM
    return await hass.config_entries.flow.async_configure(flow["flow_id"], data)


async def test_setup_prefills_both_seasons_with_current_speeds(hass, portal):
    result = await start(hass)
    assert result["step_id"] == "pumps"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"second_pump": "3", "season": "winter"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    data = result["data"]
    now = {"1": {"normal": 3400, "freeze": 2500}, "3": {"normal": 3400, "freeze": 1200}}
    assert data["speeds"] == now
    assert data["season"] == "winter"
    assert [p["number"] for p in data["pumps"]] == [1, 3]
    assert portal.controller.saves() == [] and portal.controller.toggles() == []


async def test_second_pump_can_be_left_out(hass, portal):
    result = await start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"second_pump": "none", "season": "summer"}
    )
    assert [p["number"] for p in result["data"]["pumps"]] == [1]
    assert list(result["data"]["speeds"]) == ["1"]


async def test_wrong_password_can_be_corrected(hass, portal):
    result = await start(hass, {"email": EMAIL, "password": "wrong"})
    assert result["errors"] == {"base": "invalid_auth"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], LOGIN)
    assert result["step_id"] == "pumps"


async def test_unsupported_system(hass, portal):
    portal.system_type = 1
    assert (await start(hass))["errors"] == {"base": "unsupported"}


async def test_no_variable_speed_pumps(hass, portal):
    portal.controller.pumps = {n: FakePump("Not Installed") for n in range(1, 5)}
    assert (await start(hass))["errors"] == {"base": "unsupported"}


async def test_no_pool_on_the_account(hass, portal):
    portal.locations = []
    assert (await start(hass))["errors"] == {"base": "no_pools"}


async def test_several_pools_are_offered(hass, portal):
    portal.locations.insert(
        0, {"serial_number": "SN2", "Name": "Lake", "device_type": "iaqua", "touchLink": "L2"}
    )
    result = await start(hass)
    assert result["step_id"] == "pool"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pool": SERIAL})
    assert result["step_id"] == "pumps"


async def test_same_pool_cannot_be_added_twice(hass, portal):
    result = await start(hass)
    await hass.config_entries.flow.async_configure(
        result["flow_id"], {"second_pump": "none", "season": "summer"}
    )
    result = await start(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth_updates_the_password(hass, portal):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            "email": EMAIL,
            "password": "old",
            "serial": SERIAL,
            "pumps": [],
            "speeds": {},
            "season": "winter",
        },
    )
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"password": "bad"})
    assert result["errors"] == {"base": "invalid_auth"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"password": PASSWORD}
    )
    assert result["reason"] == "reauth_successful"
    assert entry.data["password"] == PASSWORD


@pytest.mark.parametrize("secret", [PASSWORD, LINK, "TOKEN-SECRET", "STREAM-SECRET"])
async def test_setup_logs_no_secrets(hass, portal, caplog, secret):
    caplog.set_level("DEBUG")
    await start(hass)
    ours = "\n".join(r.getMessage() for r in caplog.records if "iaqualink_pumps" in r.name)
    assert secret not in ours

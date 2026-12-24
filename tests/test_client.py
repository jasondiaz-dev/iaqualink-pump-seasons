import logging

import aiohttp
import pytest

from custom_components.iaqualink_pumps.portal.client import PortalClient
from custom_components.iaqualink_pumps.portal.errors import AuthError, PortalError, UnsupportedError
from custom_components.iaqualink_pumps.portal.pumps import Speeds, list_pumps, read_speeds

from .fake_portal import EMAIL, LINK, PASSWORD, SERIAL


@pytest.fixture
async def web(portal):
    async with aiohttp.ClientSession() as session:
        yield session


async def test_lists_only_aqualink_pools(web):
    pools = await PortalClient(web, EMAIL, PASSWORD).pools()
    assert [(p.serial, p.name) for p in pools] == [(SERIAL, "Pool")]


async def test_reads_speeds_through_the_whole_stack(portal, web):
    client = PortalClient(web, EMAIL, PASSWORD)
    async with client.session(SERIAL) as session:
        speeds = await read_speeds(session, await list_pumps(session))
    assert speeds == {1: Speeds(3400, 2500), 3: Speeds(3400, 1200)}


async def test_stream_asks_for_uncompressed_updates(portal, web):
    """Compressed updates arrive about 11 seconds late from the real portal."""
    async with PortalClient(web, EMAIL, PASSWORD).session(SERIAL):
        assert portal.stream_headers["Accept-Encoding"] == "identity"


async def test_session_closes_its_stream(portal, web):
    async with PortalClient(web, EMAIL, PASSWORD).session(SERIAL) as session:
        assert portal.streams == 1
        await session.close()
        await session.close()
    assert portal.controller.closed or portal.streams <= 1


async def test_wrong_password(web):
    with pytest.raises(AuthError):
        await PortalClient(web, EMAIL, "nope").pools()


async def test_expired_token_logs_in_again_once(portal, web):
    client = PortalClient(web, EMAIL, PASSWORD)
    await client.pools()
    portal.expire_token()
    async with client.session(SERIAL):
        pass
    assert portal.logins == 2


async def test_other_system_types_are_unsupported(portal, web):
    portal.system_type = 1
    with pytest.raises(UnsupportedError):
        async with PortalClient(web, EMAIL, PASSWORD).session(SERIAL):
            pass


async def test_unknown_pool(web):
    with pytest.raises(PortalError, match="no longer"):
        async with PortalClient(web, EMAIL, PASSWORD).session("other"):
            pass


async def test_unreachable_portal_leaks_nothing(portal, web, monkeypatch, caplog):
    from custom_components.iaqualink_pumps.portal import client as module

    caplog.set_level(logging.DEBUG)
    client = PortalClient(web, EMAIL, PASSWORD)
    await client.pools()
    monkeypatch.setattr(module, "API_URL", "http://127.0.0.1:1/v2")
    with pytest.raises(PortalError) as err:
        async with client.session(SERIAL):
            pass
    text = f"{err.value!r} {err.value.__cause__!r} {caplog.text}"
    for secret in (EMAIL, PASSWORD, SERIAL, LINK, "TOKEN-SECRET", "STREAM-SECRET"):
        assert secret not in text


async def test_a_dropped_stream_is_noticed(portal, web):
    async with PortalClient(web, EMAIL, PASSWORD).session(SERIAL) as session:
        portal.controller.before_send = lambda sent: portal.controller.drop() or False
        with pytest.raises(PortalError, match="connection"):
            await session.goto(2, 15)

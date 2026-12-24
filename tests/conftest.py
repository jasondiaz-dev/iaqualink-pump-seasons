import pytest
from aiohttp.test_utils import TestServer

from custom_components.iaqualink_pumps.portal import client as client_module
from custom_components.iaqualink_pumps.portal import session as session_module

from .fake_controller import FakeController
from .fake_portal import FakePortal


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations):
    return


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(session_module, "QUIET", 0.03)


@pytest.fixture
def controller():
    return FakeController()


@pytest.fixture
async def portal(controller, socket_enabled, monkeypatch):
    fake = FakePortal(controller)
    server = TestServer(fake.app())
    await server.start_server()
    base = str(server.make_url("")).rstrip("/")
    monkeypatch.setattr(client_module, "LOGIN_URL", f"{base}/login")
    monkeypatch.setattr(client_module, "API_URL", f"{base}/v2")
    yield fake
    controller.drop()
    await server.close()

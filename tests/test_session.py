import asyncio
import time

import pytest

from custom_components.iaqualink_pumps.portal.errors import StepError
from custom_components.iaqualink_pumps.portal.screen import Button, Screen
from custom_components.iaqualink_pumps.portal.session import Session

from .fake_controller import FakeController


def tag(code: str, payload: str) -> str:
    return f"<script type='text/javascript'>parent.printNL('{code}','{payload}');</script>"


@pytest.fixture
async def fake():
    return FakeController()


@pytest.fixture
async def session(fake):
    s = Session(fake, timeout=0.3)
    await s.open()
    return s


async def to_vsp_setup(s: Session) -> None:
    await s.goto(2, 15)
    await s.press(21, on=15, expect=20)
    await s.press(17, on=20, expect=45, until=lambda x: x.button(15))


def test_screen_handles_a_tag_split_across_chunks():
    s = Screen()
    whole = tag("23", "47") + tag("24", "8||0||65535||1750||RPM")
    s.feed(whole[:70])
    s.feed(whole[70:])
    assert s.id == 47
    assert s.button(8) == Button("0", "1750", "RPM")


def test_new_screen_clears_old_items():
    s = Screen()
    s.feed(
        tag("23", "47") + tag("24", "8||0||1||1750||RPM") + tag("25", "1||x") + tag("26", "0||1||r")
    )
    s.feed(tag("23", "70"))
    assert (s.id, s.button(8), s.text(1), s.row(1), s.highlight) == (70, None, "", "", None)


def test_screen_reads_rows_highlight_and_escaped_quotes():
    s = Screen()
    s.feed(tag("23", "46") + tag("26", "0||3||3\tePump\tAux Pump"))
    s.feed(tag("40", "0||1||0") + tag("40", "0||3||1") + tag("25", r"0||Kid\'s pool"))
    assert s.row(3) == "3\tePump\tAux Pump"
    assert s.highlight == 3
    assert s.text(0) == "Kid's pool"


def test_clock_updates_are_not_changes():
    s = Screen()
    before = s.changes
    s.feed(tag("28", "12||24||26||10||30"))
    assert s.changes == before


def test_highlight_is_unknown_once_the_old_row_is_released():
    s = Screen()
    s.feed(tag("23", "46") + tag("40", "0||3||1") + tag("40", "0||3||0"))
    assert s.highlight is None


async def test_open_lands_on_home(session):
    assert session.screen.id == 1


async def test_press_on_the_wrong_screen_sends_nothing(fake, session):
    await to_vsp_setup(session)
    sent = len(fake.log)
    with pytest.raises(StepError) as err:
        await session.press(42, on=47, expect=70)
    assert err.value.screen_id == 45
    assert len(fake.log) == sent


async def test_restore_speed_defaults_is_forbidden(fake, session):
    await to_vsp_setup(session)
    with pytest.raises(StepError, match="forbidden"):
        await session.press(42, on=45, expect=45)
    assert not fake.defaults_restored


async def test_goto_only_accepts_navigation_buttons(session):
    with pytest.raises(ValueError):
        await session.goto(17, 1)


async def test_unexpected_screen_fails_at_once(fake, session):
    await to_vsp_setup(session)
    fake.before_send = lambda sent: fake.show(1) or False
    with pytest.raises(StepError) as err:
        await session.press(43, on=45, expect=46)
    assert err.value.screen_id == 1


async def test_screen_changed_by_someone_else_blocks_the_next_press(fake, session):
    await to_vsp_setup(session)
    fake.show(15)
    await asyncio.sleep(0.01)
    sent = len(fake.log)
    with pytest.raises(StepError):
        await session.press(43, on=45, expect=46)
    assert len(fake.log) == sent


async def test_no_answer_times_out(fake, session):
    fake.before_send = lambda sent: False
    with pytest.raises(StepError, match="did not answer"):
        await session.goto(2, 15)


async def test_goto_waits_for_a_fresh_screen(fake, session):
    """Asking for the screen already shown must not succeed on the old contents."""
    fake.before_send = lambda sent: False
    with pytest.raises(StepError):
        await session.goto(1, 1)


async def test_dropped_stream_rejects_pending_and_later_steps(fake):
    s = Session(fake, timeout=5)
    await s.open()
    fake.drop_after = 0
    start = time.monotonic()
    with pytest.raises(StepError, match="connection"):
        await s.goto(2, 15)
    assert time.monotonic() - start < 1
    with pytest.raises(StepError, match="connection"):
        await s.goto(2, 15)


async def test_enter_number_sends_the_whole_value(fake, session):
    await to_vsp_setup(session)
    await session.press(43, on=45, expect=46, until=lambda x: x.highlight)
    await session.press(18, on=46, expect=46, until=lambda x: x.highlight == 1)
    await session.press(17, on=46, expect=47, until=lambda x: x.button(24))
    await session.press(25, on=47, expect=70, until=lambda x: x.text(1))
    sent = len(fake.log)
    await session.enter_number(1750, until=lambda x: x.button(8) and x.button(8).line1 == "1750")
    assert session.screen.id == 47
    assert len(fake.log) == sent + 1
    assert (fake.log[-1].kind, fake.log[-1].command, fake.log[-1].text) == ("stb", 128, "1750")


async def test_enter_number_is_refused_off_the_number_screen(fake, session):
    sent = len(fake.log)
    with pytest.raises(StepError):
        await session.enter_number(1750)
    assert len(fake.log) == sent


async def test_close_closes_the_transport(fake, session):
    await session.close()
    assert fake.closed

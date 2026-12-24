import pytest

from custom_components.iaqualink_pumps.portal.errors import (
    SeasonError,
    StepError,
    UnsupportedError,
)
from custom_components.iaqualink_pumps.portal.pumps import (
    PumpRef,
    PumpStatus,
    Speeds,
    apply_speeds,
    list_pumps,
    read_speeds,
    read_status,
)
from custom_components.iaqualink_pumps.portal.session import Session

from .fake_controller import FakeController, FakePump, two_pumps

FILTER = PumpRef(1, "filter", 0, "Filter Pump")
FALLS = PumpRef(3, "aux", 4, "Waterfall")
PUMPS = [FILTER, FALLS]
SUMMER = {1: Speeds(3400, 2500), 3: Speeds(3400, 1200)}
WINTER = {1: Speeds(1750, 1750), 3: Speeds(1125, 1125)}


async def connect(fake: FakeController) -> Session:
    session = Session(fake, timeout=0.3)
    session.quiet = 0.005
    await session.open()
    return session


async def switch(fake, target=WINTER, pumps=PUMPS, steps=None):
    session = await connect(fake)
    return await apply_speeds(session, pumps, target, (steps if steps is not None else []).append)


async def test_lists_the_real_pumps():
    pumps = await list_pumps(await connect(FakeController()))
    assert pumps == PUMPS


async def test_lists_a_single_pump_pool():
    fake = FakeController(
        {n: FakePump("Filtration" if n == 1 else "Not Installed") for n in range(1, 5)}, {0: 1}
    )
    assert await list_pumps(await connect(fake)) == [FILTER]


async def test_an_aux_pump_without_a_home_button_is_left_out():
    pumps = two_pumps()
    pumps[3].aux[0] = "Slide"
    assert await list_pumps(await connect(FakeController(pumps))) == [FILTER]


async def test_finds_the_slot_an_aux_pump_uses():
    pumps = two_pumps()
    pumps[3].aux = ["N/A", "Waterfall"] + ["N/A"] * 6
    found = await list_pumps(await connect(FakeController(pumps)))
    assert found[1].slot == 2


async def test_no_filter_pump_is_unsupported():
    fake = FakeController({n: FakePump("Not Installed") for n in range(1, 5)})
    with pytest.raises(UnsupportedError):
        await list_pumps(await connect(fake))


async def test_reads_speeds_without_changing_anything():
    fake = FakeController()
    before = fake.pumps[1].slots.copy()
    assert await read_speeds(await connect(fake), PUMPS) == SUMMER
    assert fake.saves() == [] and fake.toggles() == []
    assert fake.pumps[1].slots == before


async def test_a_late_highlight_does_not_hold_up_reading():
    fake = FakeController()
    fake.late_highlight = True
    assert await read_speeds(await connect(fake), PUMPS) == SUMMER


async def test_status_off():
    status = await read_status(await connect(FakeController()))
    assert (status.freeze, status.pumps) == (False, {})


async def test_status_running_priming_offline_and_freeze():
    fake = FakeController(buttons={0: 1, 4: 3, 5: 2})
    fake.freeze = True
    fake.pumps[2].offline = True
    fake.pumps[3].priming = True
    status = await read_status(await connect(fake))
    assert status.freeze
    assert status.pumps[1] == PumpStatus(rpm=3400, watts=566)
    assert status.pumps[2] == PumpStatus(offline=True)
    assert status.pumps[3].priming and status.pumps[3].rpm is None


async def test_switch_sets_exactly_the_target():
    fake = FakeController()
    untouched = (two_pumps()[2], two_pumps()[4])
    result = await switch(fake)
    assert result.before == SUMMER and result.after == WINTER
    assert (fake.pumps[1].slots[0], fake.pumps[1].freeze) == (1750, 1750)
    assert (fake.pumps[3].slots[0], fake.pumps[3].freeze) == (1125, 1125)
    assert fake.pumps[1].slots[1:] == two_pumps()[1].slots[1:]
    assert (fake.pumps[2], fake.pumps[4]) == untouched
    assert fake.toggles() == []
    assert not fake.defaults_restored


async def test_running_pump_is_stopped_for_saves_then_restored():
    fake = FakeController()
    fake.running = {1}
    result = await switch(fake)
    assert result.restored == ["Filter Pump"]
    assert fake.running == {1}
    assert len(fake.saves()) == 2
    assert all(not s.running for s in fake.saves())
    assert {s.command for s in fake.toggles()} == {17}


async def test_nothing_is_saved_when_speeds_already_match():
    fake = FakeController()
    fake.running = {1}
    result = await switch(fake, SUMMER)
    assert result.after == SUMMER
    assert fake.saves() == [] and fake.toggles() == []


async def test_only_the_changed_pump_is_saved():
    fake = FakeController()
    await switch(fake, {1: SUMMER[1], 3: WINTER[3]})
    assert len(fake.saves()) == 1


async def test_freeze_protection_blocks_a_switch():
    fake = FakeController()
    fake.freeze = True
    with pytest.raises(SeasonError, match="[Ff]reeze"):
        await switch(fake)
    assert fake.saves() == [] and fake.toggles() == []


@pytest.mark.parametrize("button", [1, 2, 3])
async def test_spa_or_heat_blocks_a_switch(button):
    fake = FakeController()
    fake.lit = {button}
    with pytest.raises(SeasonError, match="spa and heaters"):
        await switch(fake)
    assert fake.saves() == [] and fake.toggles() == []


async def test_a_pump_started_by_someone_else_stops_the_switch():
    fake = FakeController()

    def interfere(sent):
        if sent.screen == 47 and sent.command == 44 and len(fake.saves()) == 1:
            fake.toggle(0)  # Home Assistant starts the filter pump mid-switch

    fake.before_send = interfere
    with pytest.raises(SeasonError, match="Filter Pump") as err:
        await switch(fake)
    assert len(fake.saves()) == 1
    assert fake.toggles() == []
    assert "Filter Pump normal 1750" in err.value.changed
    assert "Waterfall normal 3400" in err.value.unchanged


async def test_a_save_that_does_not_stick_is_reported():
    fake = FakeController()
    fake.ignore_save = True
    with pytest.raises(SeasonError) as err:
        await switch(fake)
    assert err.value.changed == []
    assert "Filter Pump freeze 2500" in err.value.unchanged


async def test_connection_lost_partway_says_what_was_left_off():
    fake = FakeController()
    fake.running = {1}

    def cut(sent):
        if sent.screen == 47 and sent.command == 44:
            fake.drop()
            return False

    fake.before_send = cut
    with pytest.raises(SeasonError, match="Filter Pump may be off"):
        await switch(fake)


async def test_wrong_pump_screen_stops_before_any_entry():
    fake = FakeController()
    real_show = fake.show

    def show(screen):
        if screen == 47:
            fake.selected = 2
        real_show(screen)

    fake.show = show
    with pytest.raises((SeasonError, StepError)):
        await switch(fake)
    assert not [s for s in fake.log if s.kind == "stb"]


async def test_reconfigured_pump_stops_before_any_entry():
    pumps = two_pumps()
    pumps[3].app = "Not Installed"
    fake = FakeController(pumps)
    with pytest.raises((SeasonError, StepError), match="Waterfall"):
        await switch(fake)
    assert not [s for s in fake.log if s.kind == "stb"]


@pytest.mark.parametrize("bad", [599, 3451, 1750.5, "1750", True])
async def test_bad_speeds_are_rejected_before_connecting(bad):
    fake = FakeController()
    with pytest.raises(ValueError):
        await switch(fake, {1: Speeds(bad, 1750), 3: WINTER[3]})
    assert fake.saves() == [] and fake.toggles() == []


async def test_speeds_outside_the_pumps_own_limits_are_rejected():
    pumps = two_pumps()
    pumps[1].low = 1800
    fake = FakeController(pumps)
    with pytest.raises(SeasonError, match="1800"):
        await switch(fake)
    assert fake.saves() == [] and fake.toggles() == []


async def test_one_pump_only():
    fake = FakeController()
    result = await switch(fake, {1: WINTER[1]}, [FILTER])
    assert result.after == {1: WINTER[1]}
    assert fake.pumps[3].slots[0] == 3400


async def test_progress_is_reported():
    steps = []
    await switch(FakeController(), steps=steps)
    assert any("Filter Pump" in s for s in steps) and any("Waterfall" in s for s in steps)


# ---------- never leave a pump off without saying so ----------


async def test_connection_lost_right_after_turning_a_pump_off():
    fake = FakeController()
    fake.running = {1}
    fake.after_send = lambda sent: fake.drop() if sent.screen == 1 and sent.command == 17 else None
    with pytest.raises(SeasonError, match="Filter Pump may be off") as err:
        await switch(fake)
    assert fake.running == set()
    assert err.value.left_off == ["Filter Pump"]


async def test_unexpected_screen_contents_still_report_a_pump_left_off():
    fake = FakeController()
    fake.running = {1}

    def hide_later(sent):
        if len(fake.saves()) == 2:
            fake.hide = {(47, 8)}  # speed 1 goes missing while reading back

    fake.after_send = hide_later
    with pytest.raises(SeasonError, match="Filter Pump was left off") as err:
        await switch(fake)
    assert err.value.left_off == ["Filter Pump"]


async def test_a_pump_that_is_running_after_a_failure_is_not_called_off():
    fake = FakeController()
    fake.running = {1}

    def restart(sent):
        if len(fake.saves()) == 1 and 1 not in fake.running:
            fake.running.add(1)

    fake.after_send = restart
    with pytest.raises(SeasonError) as err:
        await switch(fake)
    assert err.value.left_off == []
    assert "left off" not in str(err.value) and "may be off" not in str(err.value)


async def test_restore_is_checked_on_a_fresh_screen():
    """Someone turns the pump on just before our press, so our press turns it off."""
    fake = FakeController()
    fake.running = {1}

    def race(sent):
        if len(fake.saves()) == 2 and sent.screen == 1 and sent.command == 17:
            fake.before_send = None
            fake.toggle(0)

    fake.before_send = race
    with pytest.raises(SeasonError, match="Filter Pump") as err:
        await switch(fake)
    assert fake.running == set()
    assert err.value.left_off == ["Filter Pump"]


async def test_freeze_protection_starting_midway_stops_before_the_next_save():
    fake = FakeController()

    def freeze(sent):
        if len(fake.saves()) == 1:
            fake.freeze = True

    fake.after_send = freeze
    with pytest.raises(SeasonError, match="[Ff]reeze"):
        await switch(fake)
    assert len(fake.saves()) == 1


async def test_freeze_speed_is_not_pressed_if_the_screen_moves_first():
    """The same button number restores factory speeds on the screen before it."""
    fake = FakeController()

    def move(sent):
        if (sent.screen, sent.command) == (46, 17):
            fake.after_send = None
            fake.show(45)

    fake.after_send = move
    with pytest.raises(StepError):
        await read_speeds(await connect(fake), PUMPS)
    assert not [x for x in fake.log if x.command == 42]


async def test_changes_are_announced_before_they_happen():
    fake = FakeController()
    fake.running = {1}
    seen = []

    async def on_change(left_off):
        seen.append((list(left_off), len(fake.toggles()), len(fake.saves())))

    session = await connect(fake)
    await apply_speeds(session, PUMPS, WINTER, lambda text: None, on_change)
    assert seen[0] == (["Filter Pump"], 0, 0)
    assert seen[-1][0] == []

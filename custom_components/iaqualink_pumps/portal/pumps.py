"""Reading and changing pump speeds, one verified step at a time."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field

from .errors import PortalError, SeasonError, StepError, UnsupportedError
from .screen import Button
from .session import HOME, MENU, STATUS, Session

# Screens
_HOME, _MENU, _SETUP, _STATUS, _VSP, _PUMPS, _SPEEDS, _NUMBER = 1, 15, 20, 42, 45, 46, 47, 70
# Buttons
_SYSTEM_SETUP, _VSP_SETUP, _SPEED_SETUP, _NEXT = 21, 17, 43, 17
_FREEZE_SPEED, _SAVE = 42, 44
_BUTTON = 17  # command = this + the item's index on the screen

_APPLICATIONS = {"filter": "Filtration", "aux": "Aux Pump"}
RPM_MIN, RPM_MAX = 600, 3450

type Progress = Callable[[str], None]
type OnChange = Callable[[list[str]], Awaitable[None]]


@dataclass(frozen=True)
class PumpRef:
    """A pump the user picked."""

    number: int  # position in the controller's pump list, 1-4
    role: str  # "filter" or "aux"
    home_button: int
    name: str
    slot: int = 1  # which speed preset it runs at, 1-8


@dataclass(frozen=True)
class Speeds:
    normal: int
    freeze: int


@dataclass(frozen=True)
class PumpStatus:
    rpm: int | None = None
    watts: int | None = None
    priming: bool = False
    offline: bool = False


@dataclass(frozen=True)
class Status:
    freeze: bool = False
    pumps: dict[int, PumpStatus] = field(default_factory=dict)


@dataclass(frozen=True)
class Result:
    before: dict[int, Speeds]
    after: dict[int, Speeds]
    restored: list[str]


def validate_speeds(speeds: Speeds) -> None:
    for value in (speeds.normal, speeds.freeze):
        if type(value) is not int or not RPM_MIN <= value <= RPM_MAX:
            raise ValueError(f"{value!r} is not a whole number from {RPM_MIN} to {RPM_MAX}")


# ---------- reading ----------


async def list_pumps(session: Session) -> list[PumpRef]:
    """Find the pumps this integration can control, the filter pump first."""
    await _goto_home(session)
    home = {_plain(b.line1 + b.line2): (i, b) for i, b in session.screen.buttons().items()}
    await _open_vsp_setup(session)
    screen = session.screen
    found: list[PumpRef] = []
    roles = {app: role for role, app in _APPLICATIONS.items()}
    candidates = [
        (n, roles[_button(session, 3 + n).line1])
        for n in range(1, 5)
        if (app := screen.button(3 + n))
        and app.line1 in roles
        and (low := screen.button(7 + n))
        and low.line2 == "RPM"
    ]
    for number, role in candidates:
        if role == "filter":
            if "filterpump" in home:
                found.insert(0, PumpRef(number, role, home["filterpump"][0], "Filter Pump"))
            continue
        await _open_speed_list(session, number, role)
        for slot in range(1, 9):
            aux = session.screen.button(15 + slot)
            if aux and _plain(aux.line1) in home:
                index = home[_plain(aux.line1)][0]
                found.append(PumpRef(number, role, index, aux.line1, slot))
                break
    await _goto_home(session)
    if not any(p.role == "filter" for p in found):
        raise UnsupportedError("No variable speed filter pump was found")
    return found


async def read_speeds(session: Session, pumps: Iterable[PumpRef]) -> dict[int, Speeds]:
    speeds = {}
    for pump in pumps:
        await _open_speed_list(session, pump.number, pump.role, pump.name)
        normal = _number(_button(session, 7 + pump.slot).line1)
        await _open_freeze_speed(session, pump)
        speeds[pump.number] = Speeds(normal, _number(session.screen.text(1)))
    await _goto_home(session)
    return speeds


async def read_status(session: Session) -> Status:
    await session.goto(STATUS, _STATUS)
    await session.settle(session.quiet)
    if session.screen.id != _STATUS:
        raise StepError("The status screen closed before it was read", session.screen.id)
    freeze = False
    pumps: dict[int, PumpStatus] = {}
    current: int | None = None
    for line in session.screen.texts():
        text = line.strip("* ").lower()
        if "freeze protect" in text:
            freeze = True
        elif match := re.search(r"pump\s*(\d)$", text):
            current = int(match[1])
            pumps[current] = PumpStatus()
        elif current is not None:
            now = pumps[current]
            if match := re.match(r"rpm:\s*(\d+)", text):
                pumps[current] = PumpStatus(int(match[1]), now.watts, now.priming, now.offline)
            elif match := re.match(r"watts:\s*(\d+)", text):
                pumps[current] = PumpStatus(now.rpm, int(match[1]), now.priming, now.offline)
            elif "priming" in text:
                pumps[current] = PumpStatus(now.rpm, now.watts, True, now.offline)
            elif "offline" in text:
                pumps[current] = PumpStatus(now.rpm, now.watts, now.priming, True)
    return Status(freeze, pumps)


# ---------- changing ----------


async def apply_speeds(
    session: Session,
    pumps: list[PumpRef],
    target: dict[int, Speeds],
    progress: Progress,
    on_change: OnChange | None = None,
) -> Result:
    """Give each pump its target speeds, then prove it by reading them back.

    on_change is awaited before every press that changes something, with the names of the pumps
    that may then be off, so that an interruption at any point can be explained later.
    """
    for pump in pumps:
        validate_speeds(target[pump.number])

    before: dict[int, Speeds] = {}
    after: dict[int, Speeds] | None = None
    writing = False
    saved: list[PumpRef] = []
    stopped: list[PumpRef] = []  # turned off by us and not yet confirmed running again

    async def announce() -> None:
        if on_change:
            await on_change([p.name for p in stopped])

    try:
        progress("Checking the controller")
        await _require_no_freeze(session)
        await _goto_home(session)
        for button in session.screen.buttons().values():
            if button.state != "0" and (button.line1 == "Spa" or button.line2 == "Heat"):
                raise PortalError("Turn off the spa and heaters first, then try again")
        before = await read_speeds(session, pumps)
        to_change = [p for p in pumps if before[p.number] != target[p.number]]
        if not to_change:
            return Result(before, before, [])
        await _check_limits(session, to_change, target)

        await _goto_home(session)
        for pump in _one_per_button(pumps):
            if _is_on(session, pump):
                progress(f"Turning off {pump.name}")
                stopped.append(pump)
                await announce()
                await _toggle(session, pump, on=False)

        for pump in to_change:
            await _require_no_freeze(session)
            await _require_all_off(session, pumps)
            progress(f"Setting {pump.name}")
            await announce()
            writing = True
            await _write_speeds(session, pump, before[pump.number], target[pump.number])
            saved.append(pump)

        progress("Reading the speeds back")
        after = await read_speeds(session, pumps)
        if any(after[p.number] != target[p.number] for p in pumps):
            raise PortalError("The controller did not keep the new speeds")

        await _require_all_off(session, pumps)
        restore = stopped.copy()
        for pump in restore:
            progress(f"Turning {pump.name} back on")
            await _toggle(session, pump, on=True)
        await _goto_home(session)
        for pump in restore:
            if not _is_on(session, pump):
                raise StepError(f"{pump.name} did not stay on", session.screen.id)
        stopped.clear()
        await announce()
        return Result(before, after, [p.name for p in restore])
    except Exception as err:
        message = str(err) if isinstance(err, PortalError) else _unexpected(err)
        off, certain = await _still_off(session, stopped)
        names = [p.name for p in off]
        message += "".join(f". {n} {'was left off' if certain else 'may be off'}" for n in names)
        # Without a reading, what was saved is known but not whether it stuck.
        now = after or {
            p.number: target[p.number] if p in saved else before.get(p.number) for p in pumps
        }
        error = SeasonError(message, *_compare(pumps, before, now, target), names)
        error.uncertain = writing and after is None
        raise error from err


async def _still_off(session: Session, stopped: list[PumpRef]) -> tuple[list[PumpRef], bool]:
    """After a failure: which of the pumps we turned off are off now, and is that certain?"""
    if not stopped:
        return [], True
    try:
        await _goto_home(session)
        return [p for p in stopped if not _is_on(session, p)], True
    except Exception:  # noqa: BLE001 - whatever went wrong, the user must still be told
        return stopped, False


async def _write_speeds(session: Session, pump: PumpRef, old: Speeds, new: Speeds) -> None:
    await _open_speed_list(session, pump.number, pump.role, pump.name)
    index = 7 + pump.slot
    if new.normal != old.normal:
        await session.press(_BUTTON + index, on=_SPEEDS, expect=_NUMBER, until=lambda s: s.text(1))
        _require_value(session, old.normal)
        await session.enter_number(new.normal, until=lambda s: s.button(index) and s.button(24))
        if _button(session, index).line1 != str(new.normal):
            raise StepError(f"The controller did not accept {new.normal} for {pump.name}")
    if new.freeze != old.freeze:
        await _open_freeze_speed(session, pump)
        _require_value(session, old.freeze)
        await session.enter_number(new.freeze, until=lambda s: s.button(24))
    _require_pump(session, pump.number, pump.name)
    await session.press(_SAVE, on=_SPEEDS, expect=_VSP, until=lambda s: s.button(15))


# ---------- moving around ----------


async def _goto_home(session: Session) -> None:
    await session.goto(HOME, _HOME, until=lambda s: s.button(0))
    await session.settle(session.quiet)


async def _open_freeze_speed(session: Session, pump: PumpRef) -> None:
    """This button restores factory speeds on the screen before this one, so look twice."""
    await session.settle(session.quiet)
    _require_pump(session, pump.number, pump.name)
    await session.press(_FREEZE_SPEED, on=_SPEEDS, expect=_NUMBER, until=lambda s: s.text(1))


async def _open_vsp_setup(session: Session) -> None:
    await session.goto(MENU, _MENU)
    await session.press(_SYSTEM_SETUP, on=_MENU, expect=_SETUP, until=lambda s: s.button(0))
    if _button(session, 0).line1 != "VSP":
        raise UnsupportedError("This controller has no variable speed pump setup")
    await session.press(_VSP_SETUP, on=_SETUP, expect=_VSP, until=lambda s: s.button(15))


async def _open_speed_list(
    session: Session, number: int, role: str, name: str | None = None
) -> None:
    await _open_vsp_setup(session)
    application = _button(session, 3 + number)
    if application.line1 != _APPLICATIONS[role]:
        raise StepError(
            f"{name or f'Pump {number}'} is set up as {application.line1!r} on the controller",
            session.screen.id,
        )
    await session.press(
        _SPEED_SETUP, on=_VSP, expect=_PUMPS, until=lambda s: s.highlight and s.row(number)
    )
    if session.screen.highlight != number:
        # The portal can hold back the "now highlighted" update for 9 seconds, so only wait for
        # the old row to be released. The next screen names the pump, and that is checked.
        await session.press(
            _BUTTON + number,
            on=_PUMPS,
            expect=_PUMPS,
            until=lambda s: s.highlight in (None, number),
        )
    await session.press(
        _NEXT, on=_PUMPS, expect=_SPEEDS, until=lambda s: s.button(23) and s.button(24)
    )
    _require_pump(session, number, name)


def _require_pump(session: Session, number: int, name: str | None) -> None:
    label = session.screen.button(24)
    if not label or label.line1 != f"Pump: {number}":
        shown = label.line1 if label else "nothing"
        raise StepError(
            f"Expected {name or f'pump {number}'}, but the controller shows {shown}",
            session.screen.id,
        )


def _require_value(session: Session, value: int) -> None:
    if _number(session.screen.text(1)) != value:
        raise StepError("A speed changed while it was being edited", session.screen.id)


async def _check_limits(session: Session, pumps: list[PumpRef], target: dict[int, Speeds]) -> None:
    await _open_vsp_setup(session)
    for pump in pumps:
        low = _number(_button(session, 7 + pump.number).line1)
        high = _number(_button(session, 11 + pump.number).line1)
        for value in (target[pump.number].normal, target[pump.number].freeze):
            if not low <= value <= high:
                raise PortalError(
                    f"{value} RPM is outside the limits of {pump.name} ({low} to {high})"
                )


# ---------- on and off ----------


def _is_on(session: Session, pump: PumpRef) -> bool:
    button = session.screen.button(pump.home_button)
    if button is None or _plain(button.line1 + button.line2) != _plain(pump.name):
        raise StepError(f"{pump.name} is not where it was on the home screen", session.screen.id)
    return button.state != "0"


async def _toggle(session: Session, pump: PumpRef, *, on: bool) -> None:
    """The portal can only toggle, so look right before pressing and again after.

    The result is read from newly opened home screens, twice, because updates to the open screen
    can arrive late or belong to someone else's press.
    """
    await _goto_home(session)
    if _is_on(session, pump) == on:
        raise StepError(f"{pump.name} was switched by something else", session.screen.id)
    await session.press(_BUTTON + pump.home_button, on=_HOME, expect=_HOME)
    agreed = 0
    for _ in range(10):
        await _goto_home(session)
        agreed = agreed + 1 if _is_on(session, pump) == on else 0
        if agreed == 2:
            return
    raise StepError(
        f"{pump.name} did not turn {'on' if on else 'off'}, or something else switched it",
        session.screen.id,
    )


async def _require_no_freeze(session: Session) -> None:
    if (await read_status(session)).freeze:
        raise PortalError("Freeze protection is running, so the switch was stopped")


async def _require_all_off(session: Session, pumps: list[PumpRef]) -> None:
    await _goto_home(session)
    for pump in pumps:
        if _is_on(session, pump):
            raise StepError(f"{pump.name} was turned on by something else", session.screen.id)


# ---------- small helpers ----------


def _one_per_button(pumps: list[PumpRef]) -> list[PumpRef]:
    return list({p.home_button: p for p in reversed(pumps)}.values())[::-1]


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _number(text: str) -> int:
    if not text.strip().isdigit():
        raise StepError(f"Expected a speed but read {text!r}")
    return int(text)


def _button(session: Session, index: int) -> Button:
    button = session.screen.button(index)
    if button is None:
        raise StepError("Part of the controller's screen is missing", session.screen.id)
    return button


def _unexpected(err: Exception) -> str:
    return f"Something unexpected went wrong ({type(err).__name__})"


def _compare(
    pumps: list[PumpRef],
    before: dict[int, Speeds],
    now: dict[int, Speeds | None],
    target: dict[int, Speeds],
) -> tuple[list[str], list[str]]:
    changed, unchanged = [], []
    for pump in pumps:
        old, new = before.get(pump.number), now.get(pump.number)
        if old is None or new is None:
            continue
        for kind in ("normal", "freeze"):
            value = getattr(new, kind)
            if value != getattr(old, kind):
                changed.append(f"{pump.name} {kind} {value}")
            elif value != getattr(target[pump.number], kind):
                unchanged.append(f"{pump.name} {kind} {value}")
    return changed, unchanged

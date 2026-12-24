"""A stand-in for an AquaLink RS controller seen through the web portal.

It speaks the same update stream and accepts the same commands as the real one, so the
integration can be tested without a pool.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field


@dataclass
class FakePump:
    app: str
    slots: list[int] = field(
        default_factory=lambda: [3400, 2750, 2750, 2750, 2250, 2250, 2750, 2750]
    )
    labels: list[str] = field(default_factory=lambda: [f"Speed{i}" for i in range(1, 9)])
    aux: list[str] = field(default_factory=lambda: ["N/A"] * 8)
    freeze: int = 2500
    model: str = "ePump"
    low: int = 600
    high: int = 3450
    offline: bool = False
    priming: bool = False


@dataclass(frozen=True)
class Sent:
    kind: str
    screen: int
    command: int
    text: str | None
    running: frozenset[int]


def two_pumps() -> dict[int, FakePump]:
    """Pump 1 filters, pump 3 runs the waterfall, 2 and 4 are unused slots."""
    return {
        1: FakePump("Filtration", labels=["Pool High", "Spa"] + [f"Speed{i}" for i in range(3, 9)]),
        2: FakePump("Not Installed", freeze=1200),
        3: FakePump("Aux Pump", aux=["Waterfall"] + ["N/A"] * 7, freeze=1200),
        4: FakePump("Not Installed", freeze=1200),
    }


HOME = [
    "Filter||Pump",
    "Spa|| ",
    "Pool||Heat",
    "Spa||Heat",
    "Water-||fall",
    "Air||Blower",
    "Pool||Light",
]


class FakeController:
    """Implements the transport interface used by Session."""

    def __init__(
        self, pumps: dict[int, FakePump] | None = None, buttons: dict[int, int] | None = None
    ):
        self.pumps = pumps or two_pumps()
        self.buttons = buttons or {0: 1, 4: 3}  # home button -> pump
        self.running: set[int] = set()
        self.freeze = False
        self.lit: set[int] = set()  # other home buttons that are on, such as Spa
        self.ignore_save = False
        self.late_highlight = False  # the real portal can sit on this update for 9 seconds
        self.defaults_restored = False
        self.screen = 1
        self.selected = 1
        self.log: list[Sent] = []
        self.before_send: Callable[[Sent], bool | None] | None = None
        self.after_send: Callable[[Sent], None] | None = None
        self.hide: set[tuple[int, int]] = set()  # (screen, button) that never arrive
        self.drop_after: int | None = None
        self.closed = False
        self._draft: FakePump | None = None
        self._editing: int | str = 0
        self._on_chunk = self._on_end = None

    # ---- transport interface ----
    async def open(self, on_chunk, on_end) -> None:
        self._on_chunk, self._on_end = on_chunk, on_end
        self.closed = False

    async def close(self) -> None:
        self.closed = True

    async def send(self, kind: str, command: int, text: str | None = None) -> None:
        if self.drop_after is not None:
            if self.drop_after == 0:
                self.drop()
                return
            self.drop_after -= 1
        sent = Sent(kind, self.screen, command, text, frozenset(self.running))
        self.log.append(sent)
        if self.before_send and self.before_send(sent) is False:
            return
        self._handle(kind, command, text)
        if self.after_send:
            self.after_send(sent)

    # ---- test helpers ----
    def drop(self) -> None:
        if self._on_end:
            asyncio.get_running_loop().call_soon(self._on_end)

    def toggle(self, button: int) -> None:
        pump = self.buttons[button]
        if pump in self.running:
            if not self.freeze:
                self.running.discard(pump)
        else:
            self.running.add(pump)
        if self.screen == 1:
            self._emit(self._home_button(button))

    def saves(self) -> list[Sent]:
        return [s for s in self.log if s.screen == 47 and s.command == 44]

    def toggles(self) -> list[Sent]:
        return [s for s in self.log if s.screen == 1 and s.command >= 17]

    # ---- behaviour ----
    def _handle(self, kind: str, command: int, text: str | None) -> None:
        if kind == "stb":
            if self.screen == 70 and command == 128 and self._draft and text:
                if self._editing == "freeze":
                    self._draft.freeze = int(text)
                else:
                    self._draft.slots[self._editing] = int(text)
                self.show(47)
            return
        if command in (1, 2, 6):
            self.show({1: 1, 2: 15, 6: 42}[command])
        elif self.screen == 1 and command - 17 in self.buttons:
            self.toggle(command - 17)
        elif (self.screen, command) == (15, 21):
            self.show(20)
        elif (self.screen, command) == (20, 17):
            self.show(45)
        elif self.screen == 45:
            if command == 43:
                self.show(46)
            elif command == 41:
                self.show(20)
            elif command == 42:
                self.defaults_restored = True
        elif self.screen == 46:
            if 18 <= command <= 21:
                old, self.selected = self.selected, command - 17
                items = [("40", f"0||{old}||0"), ("40", f"0||{self.selected}||1")]
                self._emit(items[:1] if self.late_highlight else items)
            elif command == 17:
                self._draft = deepcopy(self.pumps[self.selected])
                self.show(47)
        elif self.screen == 47:
            if 25 <= command <= 32:
                self._editing = command - 25
                self.show(70)
            elif command == 42:
                self._editing = "freeze"
                self.show(70)
            elif command == 43:
                self.show(45)
            elif command == 44:
                if not self.ignore_save:
                    self.pumps[self.selected] = self._draft
                self.show(45)

    def _home_button(self, i: int) -> list[tuple[str, str]]:
        on = "1" if self.buttons.get(i) in self.running or i in self.lit else "0"
        return [("24", f"{i}||{on}||8||{HOME[i]}")]

    def show(self, screen: int) -> None:
        self.screen = screen
        if self.freeze:  # the controller itself runs the protected pumps
            self.running |= set(self.buttons.values())
        out = [("23", str(screen))]
        if screen == 1:
            for i in range(len(HOME)):
                out += self._home_button(i)
            out += [("25", "1||42º"), ("25", "5||Air Temp"), ("2D", "AquaLink Touch")]
        elif screen == 20:
            out += [("24", "0||0||1||VSP||Setup"), ("24", "11||0||1||Freeze||Protection")]
        elif screen == 42:
            lines = self._status_lines()
            out += [("25", f"{i}|| ") for i in range(10)]
            out += [("25", f"{i}||{line}") for i, line in enumerate(lines)]
        elif screen == 45:
            p = [self.pumps[n] for n in (1, 2, 3, 4)]
            for base, values in (
                (0, [f"{x.model}||" for x in p]),
                (4, [f"{x.app}||" for x in p]),
                (8, [f"{x.low}||RPM" for x in p]),
                (12, [f"{x.high}||RPM" for x in p]),
            ):
                out += [("24", f"{base + i}||0||65535||{v}") for i, v in enumerate(values)]
            out += [("24", f"{i}||0||65535||:01||") for i in range(20, 24)]
        elif screen == 46:
            out += [("26", f"0||{n}||{n}\t{x.model}\t{x.app}") for n, x in self.pumps.items()]
            out += [("40", f"0||{self.selected}||0"), ("40", f"0||{self.selected}||1")]
        elif screen == 47:
            d = self._draft or self.pumps[self.selected]
            out += [("24", f"{i}||0||65535||{v}||") for i, v in enumerate(d.labels)]
            out += [("24", f"{8 + i}||0||65535||{v}||RPM") for i, v in enumerate(d.slots)]
            out += [("24", f"{16 + i}||0||65535||{v}||") for i, v in enumerate(d.aux)]
            out += [("24", f"24||0||1||Pump: {self.selected}||Selected")]
        elif screen == 70:
            d = self._draft
            value = d.freeze if self._editing == "freeze" else d.slots[self._editing]
            out += [("25", "0||Set RPM:"), ("25", f"1||{value}")]
        out = [
            (code, text)
            for code, text in out
            if not (code == "24" and (screen, int(text.split("||")[0])) in self.hide)
        ]
        out.append(("28", "12||24||26||10||30"))
        self._emit(out)

    def _status_lines(self) -> list[str]:
        if self.freeze:
            self.running |= set(self.buttons.values())
        if not self.running:
            return ["", "", "", "No devices are currently on."]
        lines = ["*** FREEZE PROTECT ***"] if self.freeze else []
        by_pump = {pump: button for button, pump in self.buttons.items()}
        lines += [
            HOME[by_pump[n]].replace("-||", "").replace("||", " ").strip()
            for n in sorted(self.running)
        ]
        for n in sorted(self.running):
            pump = self.pumps[n]
            lines.append(f"Jandy ePUMP {n}")
            if pump.offline:
                lines.append("(Offline)")
            else:
                rpm = max(pump.slots[0], pump.freeze if self.freeze else 0)
                lines.append("*** Priming ***" if pump.priming else f"RPM: {rpm}")
                lines.append(f"Watts: {rpm // 6}")
        return lines

    def _emit(self, items: list[tuple[str, str]]) -> None:
        text = "".join(
            f"<script type='text/javascript'>parent.printNL('{code}','{payload}');</script>\n"
            for code, payload in items
        )
        loop = asyncio.get_running_loop()
        # split mid-tag, as a real network read can
        loop.call_soon(self._feed, text[:75])
        loop.call_soon(self._feed, text[75:])

    def _feed(self, text: str) -> None:
        if self._on_chunk and not self.closed:
            self._on_chunk(text)

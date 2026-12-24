"""The controller's current screen, rebuilt from the portal's update stream."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import NamedTuple

_CALL = re.compile(r"parent\.printNL\('(\w+)','((?:[^'\\]|\\.)*)'\);?\s*</script>", re.S)
_CLOCK = "28"


class Button(NamedTuple):
    state: str
    line1: str
    line2: str


class Screen:
    """What is on the controller's screen right now."""

    def __init__(self) -> None:
        self.id: int | None = None
        self.renders = 0  # how many times a screen has been opened
        self.changes = 0  # any update except the clock
        self.highlight: int | None = None
        self.on_change: Callable[[], None] | None = None
        self._buffer = ""
        self._clear()

    def _clear(self) -> None:
        self._buttons: dict[int, Button] = {}
        self._texts: dict[int, str] = {}
        self._rows: dict[int, str] = {}
        self.highlight = None

    def button(self, index: int) -> Button | None:
        return self._buttons.get(index)

    def text(self, index: int) -> str:
        return self._texts.get(index, "")

    def texts(self) -> list[str]:
        return [self._texts[i] for i in sorted(self._texts)]

    def row(self, index: int) -> str:
        return self._rows.get(index, "")

    def buttons(self) -> dict[int, Button]:
        return dict(self._buttons)

    def rows(self) -> dict[int, str]:
        return dict(self._rows)

    def feed(self, chunk: str) -> None:
        self._buffer += chunk
        end = 0
        changed = False
        for match in _CALL.finditer(self._buffer):
            end = match.end()
            changed |= self._apply(match[1], re.sub(r"\\(.)", r"\1", match[2]))
        self._buffer = self._buffer[end:]
        if changed:
            self.changes += 1
            if self.on_change:
                self.on_change()

    def _apply(self, code: str, payload: str) -> bool:
        if code == _CLOCK:
            return False
        parts = payload.split("||")
        try:
            if code == "23":
                self._clear()
                self.id = int(parts[0])
                self.renders += 1
            elif code == "24":
                padded = [*parts, "", "", "", ""]
                self._buttons[int(parts[0])] = Button(
                    padded[1], padded[3].strip(), padded[4].strip()
                )
            elif code == "25":
                self._texts[int(parts[0])] = "||".join(parts[1:]).strip()
            elif code == "26":
                self._rows[int(parts[1])] = "||".join(parts[2:])
            elif code == "40":
                row = int(parts[1])
                if parts[2] == "1":
                    self.highlight = row
                elif self.highlight == row:
                    self.highlight = None
            else:
                return False
        except ValueError, IndexError:
            return False
        return True

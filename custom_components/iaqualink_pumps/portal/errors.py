"""Errors raised by the portal client."""

from __future__ import annotations


class PortalError(Exception):
    """The portal could not be reached or answered unexpectedly."""


class AuthError(PortalError):
    """The account was refused."""


class UnsupportedError(PortalError):
    """This pool system or pump cannot be controlled by this integration."""


class StepError(PortalError):
    """A button press did not lead where it should have."""

    def __init__(self, message: str, screen_id: int | None = None) -> None:
        super().__init__(message)
        self.screen_id = screen_id


class SeasonError(PortalError):
    """A speed change stopped partway."""

    def __init__(
        self, message: str, changed: list[str], unchanged: list[str], left_off: list[str]
    ) -> None:
        super().__init__(message)
        self.left_off = left_off  # pumps this switch turned off that are not known to run again
        self.uncertain = False  # a save was sent, but the speeds could not be read afterwards
        self.changed = changed
        self.unchanged = unchanged

"""Constants."""

from datetime import timedelta

DOMAIN = "iaqualink_pumps"
SEASONS = ("winter", "summer")
UNFINISHED = "unfinished"
SPEED_KINDS = ("normal", "freeze")
POLL_INTERVAL = timedelta(minutes=5)

CONF_SERIAL = "serial"
CONF_PUMPS = "pumps"
CONF_SPEEDS = "speeds"
CONF_SEASON = "season"

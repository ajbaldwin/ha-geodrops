"""Collects Home Assistant's reports that the integration does something deprecated.

Home Assistant only logs them, so conftest.py fails the test they turn up in.
"""

import logging
import re

# Written out: importing the integration for its domain here would run its
# imports, some of which can be deprecated too, before anything is listening.
DOMAIN = "geodrops"

# "Detected that custom integration 'geodrops' accesses ..." and
# "The deprecated function x was called from geodrops. ...".
_NAMES_US = re.compile(rf"integration '{DOMAIN}'|The deprecated .+ from {DOMAIN}\.")
# Reports about a class or an entity are logged as if by the module it is in.
_OUR_LOGGERS = f"custom_components.{DOMAIN}"


class _Collector(logging.Handler):
    """Keeps the text of each report."""

    def __init__(self):
        super().__init__(logging.WARNING)
        self.reports = []

    def emit(self, record):
        message = record.getMessage()
        if _NAMES_US.search(message) or (
            record.name.startswith(_OUR_LOGGERS)
            and ("deprecated" in message or "will stop working" in message)
        ):
            self.reports.append(message)


_collector = _Collector()


def listen():
    """Start collecting. This isn't caplog, because a test can clear that."""
    logging.getLogger().addHandler(_collector)


def take_reports():
    """Return the reports since the last call, and forget them."""
    reports = _collector.reports[:]
    _collector.reports.clear()
    return reports

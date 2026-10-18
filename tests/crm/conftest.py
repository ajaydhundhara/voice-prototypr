"""Reports, after a test run, where each unfinished journey step stopped."""

import pytest
from journey import JourneyIncomplete

_stopped_at: dict[str, str] = {}


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    expected = item.get_closest_marker("xfail") is not None
    if expected and call.excinfo is not None and isinstance(call.excinfo.value, JourneyIncomplete):
        _stopped_at[item.name] = f"{type(call.excinfo.value).__name__}: {call.excinfo.value}"
    return report


def pytest_terminal_summary(terminalreporter):
    if not _stopped_at:
        return
    terminalreporter.section("first journey: where each unfinished step stops")
    for name, reason in _stopped_at.items():
        terminalreporter.write_line(f"{name}: {reason}")

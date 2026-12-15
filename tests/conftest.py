"""Tests conftest."""

import os

import pytest

TEST_TYPE_MARKERS = ("unit", "integration", "e2e")


def pytest_configure(config: pytest.Config) -> None:
    """Register test type markers.

    The shared `run-test` target points pytest at this repo's `pyproject.toml`, which
    doesn't register them, so register them here, next to where they are applied.
    """
    for marker in TEST_TYPE_MARKERS:
        config.addinivalue_line("markers", f"{marker}: {marker} tests.")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Mark test types."""
    unit_tests_dir = os.path.join(config.rootpath, "tests/unit")
    integration_tests_dir = os.path.join(config.rootpath, "tests/integration")
    e2e_tests_dir = os.path.join(config.rootpath, "tests/e2e")

    for item in items:
        test_path = str(item.fspath)
        if test_path.startswith(unit_tests_dir):
            item.add_marker("unit")
        elif test_path.startswith(integration_tests_dir):
            item.add_marker("integration")
        elif test_path.startswith(e2e_tests_dir):
            item.add_marker("e2e")

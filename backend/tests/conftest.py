"""Root pytest configuration: automatically tag tests by pyramid layer directory."""

from __future__ import annotations

from pathlib import Path

import pytest

_DIR_TO_MARKER: dict[str, str] = {
    "unit": "unit",
    "integration": "integration",
    "contract": "contract",
    "e2e": "e2e",
    "failure": "failure",
    "load": "load",
}


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Apply pyramid layer markers automatically based on tests/<layer>/ path."""
    for item in items:
        parts = Path(str(item.fspath)).parts
        for idx, part in enumerate(parts):
            if part == "tests" and idx + 1 < len(parts):
                layer = parts[idx + 1]
                marker_name = _DIR_TO_MARKER.get(layer)
                if marker_name is not None:
                    item.add_marker(getattr(pytest.mark, marker_name))
                break

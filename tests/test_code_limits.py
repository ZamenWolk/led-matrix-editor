"""Source files stay readable in one sitting. The frontend has the same limit in eslint.config.js."""

from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
MAX_CODE_LINES = 500  # blank and comment lines do not count
SOURCES = sorted(
    [*ROOT.glob("custom_components/**/*.py"), *ROOT.glob("tools/*.py"), ROOT / "dev" / "server.py", *ROOT.glob("firmware/**/*.h")]
)


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: str(p.relative_to(ROOT)))
def test_file_is_not_too_long(path):
    lines = [line.strip() for line in path.read_text().splitlines()]
    code = sum(1 for line in lines if line and not line.startswith(("#" if path.suffix == ".py" else "//")))
    assert code <= MAX_CODE_LINES, f"{code} lines of code: split the file"

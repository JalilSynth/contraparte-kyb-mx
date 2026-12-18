import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

FIXTURES = ROOT / "tests" / "fixtures"


@pytest.fixture(scope="session")
def screener():
    from contraparte.screen import Screener

    return Screener.from_folder(FIXTURES)

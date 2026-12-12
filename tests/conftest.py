import copy
import json
from functools import cache
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"
YOUTUBE_FIXTURES = ["youtube_music", "youtube_multilang", "youtube_short"]


@cache
def _load(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.info.json").read_text(encoding="utf-8"))


def load_fixture(name: str) -> dict:
    """A fresh copy of a recorded info dict (see scripts/record_fixture.py)."""
    return copy.deepcopy(_load(name))

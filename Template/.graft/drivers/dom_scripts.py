"""Load packaged JavaScript relative to the driver, independent of the project cwd."""

from functools import cache
from pathlib import Path


_DOM = Path(__file__).with_name("dom")


@cache
def load_script(name):
    return (_DOM / f"{name}.js").read_text(encoding="utf-8")

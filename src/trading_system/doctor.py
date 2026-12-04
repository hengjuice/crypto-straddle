"""Check the installed engine and venue bindings without making network calls."""

import importlib
import platform
from importlib.metadata import version


def check_installation() -> dict[str, str]:
    checks = {"python": platform.python_version(), "nautilus_trader": version("nautilus_trader")}
    for venue in ("coinbase", "dydx"):
        module = importlib.import_module(f"nautilus_trader.adapters.{venue}")
        checks[venue] = f"OK ({module.__name__})"
    return checks


def main() -> None:
    for name, result in check_installation().items():
        print(f"{name}: {result}")
    print("Offline checks only; exchange connectivity has not been tested.")

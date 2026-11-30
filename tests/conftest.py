"""Import the integration's HA-free modules (parsers, models) without Home Assistant.

Registers ``custom_components.fritzbox_line`` as a bare namespace so ``__init__.py`` (which
imports homeassistant) is not executed for these unit tests.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent / "custom_components"

for name, path in (
    ("custom_components", _ROOT),
    ("custom_components.fritzbox_line", _ROOT / "fritzbox_line"),
):
    module = types.ModuleType(name)
    module.__path__ = [str(path)]
    sys.modules.setdefault(name, module)

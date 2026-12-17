"""Load the hass-free modules as a stub package so core tests don't need Home Assistant installed."""

import sys
import types
from pathlib import Path

PKG_DIR = Path(__file__).parent.parent / "custom_components" / "led_playlist"

if "led_playlist_core" not in sys.modules:
    pkg = types.ModuleType("led_playlist_core")
    pkg.__path__ = [str(PKG_DIR)]
    sys.modules["led_playlist_core"] = pkg

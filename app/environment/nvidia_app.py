"""The NVIDIA App's "Automatically optimize newly added games and apps" (owner 2026-12-30): while it is on, the NVIDIA
App writes its own settings into a game when the game closes, so the next run is not the one that was asked for.

The switch is EnableAutomaticApplyOPS in the user's NvBackend\\config.xml: 1 on, 0 off, written as it is switched (read
on two PCs, NVIDIA App 11.0.9)."""
import logging
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Mapping

logger = logging.getLogger(__name__)
TEXT = ("The NVIDIA App changes game settings by itself on this PC. It can change them between two runs, and such a "
        "run does not count.")
HOW = ('Turn it off: NVIDIA App > Settings > Features > "Automatically optimize newly added games and apps".')


def optimizes_games(env: Mapping[str, str] = os.environ, platform: str = sys.platform) -> bool:
    """Whether the NVIDIA App is installed and that switch is on. Anything not readable is False: never a guess."""
    if platform != "win32" or not env.get("LOCALAPPDATA") or not env.get("ProgramFiles"):
        return False
    company = "NVIDIA Corporation"
    if not (Path(env["ProgramFiles"]) / company / "NVIDIA App" / "CEF" / "NVIDIA App.exe").is_file():
        return False                    # taken off: its settings file can stay behind
    file = Path(env["LOCALAPPDATA"]) / company / "NVIDIA App" / "NvBackend" / "config.xml"
    try:
        settings = {s.get("name"): s.get("value") for s in ET.fromstring(file.read_bytes()).iter("Setting")}
    except (OSError, ET.ParseError) as e:
        logger.info("The NVIDIA App's settings could not be read: %s", e)
        return False
    return settings.get("EnableAutomaticApplyOPS") == "1"

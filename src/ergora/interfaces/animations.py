"""Dual-tier pure-character animation catalog and renderer for CLI, CI, and Web console.

Provides a 90% minimalist geometric/engineering animation pool and a 10% original
character easter-egg pool, plus validated loading of user-local packs installed
under ``<ergora_home>/animations/packs/*.json``. All built-in animations are
100% original pure-text frames (no third-party binary media in the repository).
"""

from __future__ import annotations

import json
import math
import os
import random
import re
import select
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ergora.interfaces.brand import BRAND_NAME
from ergora.storage.assets import is_link, read_regular_bytes

ANIMATION_SCHEMA_VERSION = 1
MAX_STARTUP_DURATION_MS = 450
MIN_DURATION_MS = 50
MAX_COLS = 120
MAX_ROWS = 60
MAX_TITLE_CHARS = 120
DEFAULT_STARTUP_EASTER_EGG_RATE = 0.10
DEFAULT_ACTIVITY_EASTER_EGG_RATE = 0.08
MAX_LOCAL_PACK_BYTES = 524_288
MAX_LOCAL_PACKS = 200
VALID_SCENES = frozenset({"startup", "idle", "working", "goal_lock", "success", "error"})
VALID_CATEGORIES = frozenset({"geometry", "easter_egg"})
VALID_MODES = frozenset({"minimal", "default", "fun", "off"})

_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_SGR_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*m")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,79}\Z")
_WINDOWS_RESERVED_STEMS = frozenset(
    {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
)

# Obsidian ANSI foreground shortcuts (24-bit TrueColor)
_R = "\x1b[0m"
_B = "\x1b[38;2;91;156;246m"  # accent blue
_G = "\x1b[38;2;63;185;120m"  # status ok emerald
_V = "\x1b[38;2;158;123;255m"  # goal lock violet
_W = "\x1b[38;2;230;233;239m"  # primary text
_M = "\x1b[38;2;148;155;168m"  # secondary text
_D = "\x1b[38;2;99;107;120m"  # muted steel
_Y = "\x1b[38;2;217;155;56m"  # warn amber
_E = "\x1b[38;2;224;90;90m"  # error coral
_S = "\x1b[38;2;196;204;216m"  # stainless steel highlight
_P = "\x1b[38;2;242;166;179m"  # soft blush


def is_windows_reserved_name(name: str) -> bool:
    """Return True if the base filename stem is a Windows reserved device name."""
    stem = name.split(".", 1)[0].strip().lower()
    return stem in _WINDOWS_RESERVED_STEMS


def has_unsafe_control_chars(text: str) -> bool:
    """Return True if ``text`` contains any C0/C1 control char other than LF."""
    return any((ord(ch) < 32 and ch != "\n") or 0x7F <= ord(ch) <= 0x9F for ch in text)


def has_unsafe_ansi_escapes(text: str) -> bool:
    """Return True if ``text`` contains non-SGR escape sequences (OSC/DCS/cursor/C0/C1)."""
    return has_unsafe_control_chars(_SGR_ESCAPE_RE.sub("", text))


def strip_ansi(text: str) -> str:
    """Remove ANSI CSI escape sequences for plain-text and CI log rendering."""
    return _ANSI_ESCAPE_RE.sub("", text)


def _measure(frames: list[str]) -> tuple[int, int]:
    cols = 0
    rows = 0
    for frame in frames:
        lines = strip_ansi(frame).splitlines() or [""]
        rows = max(rows, len(lines))
        for line in lines:
            cols = max(cols, len(line))
    return cols, rows


def _pack(
    anim_id: str,
    title: str,
    scene: str,
    category: str,
    **spec: Any,
) -> dict[str, Any]:
    frames_ansi: list[str] = spec["frames_ansi"]
    frames_plain: list[str] = spec["frames_plain"]
    cols, rows = _measure(frames_plain)
    return {
        "schema_version": ANIMATION_SCHEMA_VERSION,
        "id": anim_id,
        "title": title,
        "scene": scene,
        "category": category,
        "weight": spec.get("weight", 1.0),
        "fps": spec.get("fps", 12.0),
        "duration_ms": spec.get("duration_ms", 400),
        "cols": cols,
        "rows": rows,
        "frames_ansi": frames_ansi,
        "frames_plain": frames_plain,
        "reduced_motion_frame": spec.get("reduced_motion_frame") or frames_plain[-1],
        "attribution": spec.get("attribution"),
    }


def _builtin_geometry_animations() -> list[dict[str, Any]]:
    return [
        _pack(
            "convergent-prism",
            "Convergent Prism",
            "startup",
            "geometry",
            frames_ansi=[
                f"{_D}─{_R}       {_D}·{_R}\n{_M}─{_R}   {_D}◇{_R}\n{_D}─{_R}       {_D}·{_R}",
                f"{_M}──╮{_R}\n{_S}─{_W}◇{_R}\n{_M}──╯{_R}",
                f"{_M}───╮{_R}\n{_S}──{_W}◈{_R}  {_M}ergora{_R}\n{_M}───╯{_R}",
                f"{_M}───╮{_R}\n{_S}──{_W}◈{_R}  {_W}{BRAND_NAME}{_R}\n{_M}───╯{_R}",
            ],
            frames_plain=[
                "-     .\n-   .\n-     .",
                "--.\n-<>\n--'",
                "---.\n--<>  ergora\n---'",
                "---.\n--<>  Ergora\n---'",
            ],
            fps=10.0,
            duration_ms=400,
            weight=1.4,
        ),
        _pack(
            "dag-pulse",
            "DAG Pulse",
            "startup",
            "geometry",
            frames_ansi=[
                f"{_D}○──○──○  ergora{_R}",
                f"{_S}●{_D}──○──○  ergora{_R}",
                f"{_S}●{_D}──{_S}●{_D}──○  ergora{_R}",
                f"{_S}●{_D}──{_S}●{_D}──{_W}◈{_R}  {_W}Ergora{_R}",
            ],
            frames_plain=[
                "o--o--o  ergora",
                "*--o--o  ergora",
                "*--*--o  ergora",
                "*--*-<>  Ergora",
            ],
            fps=10.0,
            duration_ms=380,
            weight=1.2,
        ),
        _pack(
            "matrix-sweep",
            "Matrix Sweep",
            "startup",
            "geometry",
            frames_ansi=[
                f"{_D}⣿░░░░░{_R}  {_D}ergora{_R}",
                f"{_M}▓{_D}⣿░░░░{_R}  {_M}ergora{_R}",
                f"{_D}░{_M}▓{_S}⣿{_D}░░░{_R}  {_M}ergora{_R}",
                f"{_D}░░░{_S}▓{_W}⣿{_D}░{_R}  {_W}Ergora{_R}",
                f"{_W}◈{_D} ━━━━{_R}  {_W}Ergora{_R}",
            ],
            frames_plain=[
                "#.....  ergora",
                "=#....  ergora",
                ".=#...  ergora",
                "...=#.  Ergora",
                "<> ---  Ergora",
            ],
            fps=12.0,
            duration_ms=420,
            weight=1.0,
        ),
        _pack(
            "hash-seal",
            "Hash Seal",
            "startup",
            "geometry",
            frames_ansi=[
                f"{_D}[a7f01c]{_R} {_M}ergora{_R}",
                f"{_M}[3e9d2b]{_R} {_M}ergora{_R}",
                f"{_S}[7b1bbf]{_R} {_W}Ergora{_R}",
                f"{_W}[◈ SEAL]{_R} {_W}Ergora{_R}",
            ],
            frames_plain=[
                "[a7f01c] ergora",
                "[3e9d2b] ergora",
                "[7b1bbf] Ergora",
                "[<> OK ] Ergora",
            ],
            fps=10.0,
            duration_ms=380,
            weight=1.0,
        ),
        _pack(
            "prism-converge",
            "Prism Converge",
            "startup",
            "geometry",
            frames_ansi=[
                f"{_D}━{_R}       {_D}━{_R}",
                f"{_M}━━{_R}  {_S}◇{_R}  {_M}━━{_R}",
                f"{_S}━━━{_W}◈{_S}━━━{_R}  {_W}Ergora{_R}",
            ],
            frames_plain=[
                "-       -",
                "--  .  --",
                "---<>---  Ergora",
            ],
            fps=9.0,
            duration_ms=340,
            weight=1.0,
        ),
        _pack(
            "frame-corner",
            "Frame Corner",
            "startup",
            "geometry",
            frames_ansi=[
                f"{_D}┌          ┐{_R}\n{_D}└          ┘{_R}",
                f"{_S}┌─{_D}        {_S}─┐{_R}\n{_S}└─{_D}        {_S}─┘{_R}",
                f"{_D}┌─{_W} ◈ Ergora {_D}─┐{_R}\n{_D}└────────────┘{_R}",
            ],
            frames_plain=[
                "+          +\n+          +",
                "+-        -+\n+-        -+",
                "+- <> Ergora -+\n+-------------+",
            ],
            fps=9.0,
            duration_ms=340,
            weight=1.0,
        ),
        _pack(
            "diamond-breath",
            "Diamond Breath",
            "idle",
            "geometry",
            frames_ansi=[f"{_D}◇{_R}", f"{_M}◈{_R}", f"{_B}◈{_R}", f"{_M}◈{_R}"],
            frames_plain=[".", "o", "<>", "o"],
            fps=2.0,
            duration_ms=2000,
            weight=1.3,
        ),
        _pack(
            "horizon-dot",
            "Horizon Dot",
            "idle",
            "geometry",
            frames_ansi=[f"{_D}·{_R}", f"{_M}∘{_R}", f"{_B}○{_R}", f"{_M}∘{_R}"],
            frames_plain=[".", "o", "O", "o"],
            fps=2.0,
            duration_ms=2000,
            weight=1.0,
        ),
        _pack(
            "braille-orbit",
            "Braille Orbit",
            "working",
            "geometry",
            frames_ansi=[f"{_B}{ch}{_R}" for ch in "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"],
            frames_plain=["|", "/", "-", "\\", "|", "/", "-", "\\", "|", "/"],
            fps=10.0,
            duration_ms=1000,
            weight=1.4,
        ),
        _pack(
            "node-relay",
            "Node Relay",
            "working",
            "geometry",
            frames_ansi=[
                f"{_B}●{_D}○○{_R}",
                f"{_D}○{_G}●{_D}○{_R}",
                f"{_D}○○{_V}●{_R}",
                f"{_D}○{_B}●{_D}○{_R}",
            ],
            frames_plain=["*oo", "o*o", "oo*", "o*o"],
            fps=6.0,
            duration_ms=660,
            weight=1.2,
        ),
        _pack(
            "wave-bars",
            "Wave Bars",
            "working",
            "geometry",
            frames_ansi=[
                f"{_B}▁▂▃{_D}▂▁{_R}",
                f"{_D}▁{_B}▂▃▄{_D}▂{_R}",
                f"{_D}▁▂{_G}▃▄▅{_R}",
                f"{_D}▁{_B}▂▃▄{_D}▂{_R}",
            ],
            frames_plain=[".-=-.", ".-=#-", "..-=#", ".-=#-"],
            fps=8.0,
            duration_ms=500,
            weight=1.0,
        ),
        _pack(
            "scan-beam",
            "Scan Beam",
            "working",
            "geometry",
            frames_ansi=[
                f"{_D}[{_B}=={_D}    ]{_R}",
                f"{_D}[ {_B}=={_D}   ]{_R}",
                f"{_D}[  {_G}=={_D}  ]{_R}",
                f"{_D}[   {_V}=={_D} ]{_R}",
                f"{_D}[    {_V}=={_D}]{_R}",
            ],
            frames_plain=["[==    ]", "[ ==   ]", "[  ==  ]", "[   == ]", "[    ==]"],
            fps=8.0,
            duration_ms=620,
            weight=1.0,
        ),
        _pack(
            "goal-seal",
            "Goal Contract Seal",
            "goal_lock",
            "geometry",
            frames_ansi=[
                f"{_D}○─{_V}[GOAL]{_D}─○{_R}",
                f"{_B}●─{_V}[GOAL]{_B}─●{_R}",
                f"{_V}◈━[GOAL LOCKED]━◈{_R}",
            ],
            frames_plain=[
                "o-[GOAL]-o",
                "*-[GOAL]-*",
                "<>=[GOAL LOCKED]=<>",
            ],
            fps=8.0,
            duration_ms=380,
            weight=1.5,
        ),
        _pack(
            "check-seal",
            "Verified Seal",
            "success",
            "geometry",
            frames_ansi=[f"{_D}○{_R}", f"{_G}◈{_R}", f"{_G}✓ verified{_R}"],
            frames_plain=["o", "<>", "[OK] verified"],
            fps=10.0,
            duration_ms=300,
            weight=1.5,
        ),
        _pack(
            "fence-alert",
            "Fence Alert",
            "error",
            "geometry",
            frames_ansi=[f"{_Y}!{_R}", f"{_E}▲ blocked{_R}"],
            frames_plain=["!", "[!] blocked"],
            fps=8.0,
            duration_ms=250,
            weight=1.5,
        ),
    ]


def _builtin_easter_egg_animations() -> list[dict[str, Any]]:
    # All 100% original Apache-2.0 character art (no third-party copyrighted bitmaps).
    bowl_f1_a = (
        f"  {_S}╭───────╮{_R}\n"
        f" {_S}╰━━━━━━━╯{_R}\n"
        f"{_B}╱{_W}( {_B}◉{_W} . {_B}◉{_W} ){_B}╲{_R}\n"
        f"  {_W}╰[{_B}≈{_W}]╯{_R}"
    )
    bowl_f2_a = (
        f"  {_S}╭───────╮{_R}\n"
        f" {_S}╰━━━━━━━╯{_R}\n"
        f"{_B}╱{_W}( {_B}─{_W} . {_B}─{_W} ){_B}╲{_R}\n"
        f"  {_W}╰[{_B}≈{_W}]╯{_R}"
    )
    bowl_f3_a = (
        f"  {_S}╭───────╮{_R}  {_V}LOCK{_R}\n"
        f" {_S}╰━━━━━━━╯{_R}\n"
        f"{_B}╱{_P}*{_W}({_B}◉{_W}.{_B}◉{_W}){_P}*{_B}╲{_R}\n"
        f"  {_W}╰[{_B}≈{_W}]╯{_R}"
    )
    bowl_f1_p = "  .-------.\n  |=======|\n /( o . o )\\\n   \\[~]/"
    bowl_f2_p = "  .-------.\n  |=======|\n /( - . - )\\\n   \\[~]/"
    bowl_f3_p = "  .-------.  LOCK\n  |=======|\n /(*o . o*)\\\n   \\[~]/"

    return [
        _pack(
            "chibi-bowl-lock",
            "Steel Bowl Goal Lock",
            "goal_lock",
            "easter_egg",
            frames_ansi=[bowl_f1_a, bowl_f2_a, bowl_f3_a],
            frames_plain=[bowl_f1_p, bowl_f2_p, bowl_f3_p],
            fps=8.0,
            duration_ms=380,
            weight=1.6,
        ),
        _pack(
            "chibi-bowl-startup",
            "Steel Bowl Boot",
            "startup",
            "easter_egg",
            frames_ansi=[bowl_f1_a, bowl_f2_a, bowl_f1_a],
            frames_plain=[bowl_f1_p, bowl_f2_p, bowl_f1_p],
            fps=8.0,
            duration_ms=390,
            weight=1.5,
        ),
        _pack(
            "chibi-bowl-tap",
            "Steel Bowl Tap",
            "working",
            "easter_egg",
            frames_ansi=[
                f"{_S}╭━━━╮{_R} {_Y}d{_R}  {_B}(◉.◉){_R}",
                f"{_S}╭━━━╮{_R}{_Y}♪{_R}   {_B}(─.─){_R}",
                f"{_S}╭━━━╮{_R} {_Y}d{_R}  {_B}(◉.◉){_R}",
            ],
            frames_plain=[
                "[===] d  (o.o)",
                "[===]*   (-.-)",
                "[===] d  (o.o)",
            ],
            fps=6.0,
            duration_ms=500,
            weight=1.3,
        ),
        _pack(
            "chibi-bowl-think",
            "Steel Bowl Thinking",
            "idle",
            "easter_egg",
            frames_ansi=[
                f"{_S}[━━━]{_R} {_B}(◉.◉){_R} {_M}?{_R}",
                f"{_S}[━━━]{_R} {_B}(◉.◉){_R} {_V}??{_R}",
                f"{_S}[━━━]{_R} {_B}(─.─){_R} {_M}·{_R}",
            ],
            frames_plain=[
                "[===] (o.o) ?",
                "[===] (o.o) ??",
                "[===] (-.-) .",
            ],
            fps=2.5,
            duration_ms=1200,
            weight=1.2,
        ),
        _pack(
            "chibi-bowl-thumbsup",
            "Steel Bowl Approved",
            "success",
            "easter_egg",
            frames_ansi=[
                f"{_S}[━━━]{_R} {_B}(◉‿◉){_R} {_G}b d{_R}",
                f"{_S}[━━━]{_R} {_G}(^‿^){_R} {_G}b d ✓{_R}",
            ],
            frames_plain=[
                "[===] (o_o) b d",
                "[===] (^_^) b d [OK]",
            ],
            fps=6.0,
            duration_ms=340,
            weight=1.3,
        ),
        _pack(
            "chibi-bowl-panic",
            "Steel Bowl Spiral Alert",
            "error",
            "easter_egg",
            frames_ansi=[
                f"{_S}[━━━]{_R} {_E}(@_@){_R} {_Y}!{_R}",
                f"{_S}[━━━]{_R} {_E}(>_<){_R} {_E}!!{_R}",
            ],
            frames_plain=[
                "[===] (@_@) !",
                "[===] (>_<) !!",
            ],
            fps=6.0,
            duration_ms=340,
            weight=1.2,
        ),
        _pack(
            "terminal-crab",
            "Terminal Crab",
            "startup",
            "easter_egg",
            frames_ansi=[
                f"{_E}(\\/){_W}(°,,,°){_E}(\\/){_R}",
                f"{_E}(||){_W}(°,,,°){_E}(||){_R}",
                f"{_E}(\\/){_W}(^,,,^){_E}(\\/){_R}",
            ],
            frames_plain=[
                "(\\/)(o,,,o)(\\/)",
                "(||)(o,,,o)(||)",
                "(\\/)(^,,,^)(\\/)",
            ],
            fps=8.0,
            duration_ms=380,
            weight=1.2,
        ),
        _pack(
            "pixel-frog",
            "Milk Frog",
            "idle",
            "easter_egg",
            frames_ansi=[
                f"{_G}(•_•){_R} {_B}·{_R}",
                f"{_G}(•_•){_R} {_B}∘{_R}",
                f"{_G}(-_-){_R} {_B}○{_R}",
                f"{_G}(•_•){_R}  ",
            ],
            frames_plain=["(o_o) .", "(o_o) o", "(-_-) O", "(o_o)  "],
            fps=2.5,
            duration_ms=1600,
            weight=1.1,
        ),
        _pack(
            "retro-pocket-pet",
            "Pocket Digital Pet",
            "startup",
            "easter_egg",
            frames_ansi=[
                f"{_M}( • ᴗ • ){_R}",
                f"{_B} ( • ᴗ • ){_R}",
                f"{_G}( ^ ᴗ ^ ){_R} {_W}Ergora{_R}",
            ],
            frames_plain=[
                "( o _ o )",
                " ( o _ o )",
                "( ^ _ ^ ) Ergora",
            ],
            fps=8.0,
            duration_ms=380,
            weight=1.0,
        ),
        _pack(
            "codex-orb",
            "Obsidian Orb",
            "working",
            "easter_egg",
            frames_ansi=[
                f"{_D}╭({_W}● ●{_D})╮{_R}",
                f"{_B}╭({_W}● ●{_B})╮{_R}",
                f"{_V}╭({_W}─ ─{_V})╮{_R}",
                f"{_G}╭({_W}● ●{_G})╮{_R}",
            ],
            frames_plain=["((o o))", "((O O))", "((- -))", "((o o))"],
            fps=6.0,
            duration_ms=660,
            weight=1.1,
        ),
        _pack(
            "meme-67-seal",
            "67 Signal Tick",
            "startup",
            "easter_egg",
            frames_ansi=[
                f"{_M}[ 67 ··· ]{_R}",
                f"{_B}[ 67 ··· ]{_R} {_V}◈{_R}",
                f"{_V}[ ◈ 67 ]{_R} {_W}Ergora{_R}",
            ],
            frames_plain=[
                "[ 67 ... ]",
                "[ 67 ... ] <>",
                "[ <> 67 ] Ergora",
            ],
            fps=8.0,
            duration_ms=380,
            weight=0.9,
        ),
    ]


BUILTIN_ANIMATIONS: tuple[dict[str, Any], ...] = tuple(
    _builtin_geometry_animations() + _builtin_easter_egg_animations()
)


def _validate_pack_identity(pack: dict[str, Any]) -> str:
    if pack.get("schema_version") != ANIMATION_SCHEMA_VERSION:
        raise ValueError(f"Unsupported animation pack schema_version: {pack.get('schema_version')!r}")
    anim_id = pack.get("id")
    if not isinstance(anim_id, str) or not _ID_RE.match(anim_id) or is_windows_reserved_name(anim_id):
        raise ValueError(f"Invalid animation pack id: {anim_id!r}")
    title = pack.get("title")
    if not isinstance(title, str) or not title.strip() or len(title) > MAX_TITLE_CHARS or has_unsafe_control_chars(title):
        raise ValueError(f"Invalid animation pack title: {title!r}")
    scene = pack.get("scene")
    if scene not in VALID_SCENES:
        raise ValueError(f"Unsupported animation scene: {scene!r}")
    if pack.get("category") not in VALID_CATEGORIES:
        raise ValueError(f"Unsupported animation category: {pack.get('category')!r}")
    return str(scene)


def _validate_pack_metrics(pack: dict[str, Any], scene: str) -> None:
    fps = pack.get("fps")
    if not isinstance(fps, int | float) or isinstance(fps, bool) or not math.isfinite(float(fps)) or not 0.5 <= float(fps) <= 60.0:
        raise ValueError(f"Animation fps must be finite between 0.5 and 60: {fps!r}")
    duration_ms = pack.get("duration_ms")
    if not isinstance(duration_ms, int) or isinstance(duration_ms, bool) or duration_ms < MIN_DURATION_MS:
        raise ValueError(f"Animation duration_ms must be >= {MIN_DURATION_MS}: {duration_ms!r}")
    if scene == "startup" and duration_ms > MAX_STARTUP_DURATION_MS:
        raise ValueError(f"Startup animation duration_ms exceeds {MAX_STARTUP_DURATION_MS}ms: {duration_ms}")
    weight = pack.get("weight", 1.0)
    if not isinstance(weight, int | float) or isinstance(weight, bool) or not math.isfinite(float(weight)) or float(weight) <= 0:
        raise ValueError(f"Animation weight must be finite and positive: {weight!r}")
    cols, rows = pack.get("cols"), pack.get("rows")
    if not isinstance(cols, int) or isinstance(cols, bool) or not 1 <= cols <= MAX_COLS:
        raise ValueError(f"Animation cols must be an integer in 1..{MAX_COLS}: {cols!r}")
    if not isinstance(rows, int) or isinstance(rows, bool) or not 1 <= rows <= MAX_ROWS:
        raise ValueError(f"Animation rows must be an integer in 1..{MAX_ROWS}: {rows!r}")


def _validate_pack_frames(pack: dict[str, Any]) -> None:
    frames_ansi = pack.get("frames_ansi")
    frames_plain = pack.get("frames_plain")
    if (
        not isinstance(frames_ansi, list)
        or not isinstance(frames_plain, list)
        or not frames_ansi
        or len(frames_ansi) != len(frames_plain)
        or not all(isinstance(frame, str) for frame in frames_ansi)
        or not all(isinstance(frame, str) for frame in frames_plain)
    ):
        raise ValueError("Animation frames_ansi and frames_plain must be non-empty equal-length string lists")
    if any(has_unsafe_control_chars(frame) for frame in frames_plain):
        raise ValueError("Animation frames_plain must not contain ANSI escapes or control characters")
    if any(has_unsafe_ansi_escapes(frame) for frame in frames_ansi):
        raise ValueError("Animation frames_ansi may only contain safe SGR color sequences")
    reduced = pack.get("reduced_motion_frame")
    if not isinstance(reduced, str) or not reduced or has_unsafe_control_chars(reduced):
        raise ValueError("Animation reduced_motion_frame must be a non-empty plain string without control characters")


def _validate_pack_attribution(attribution: Any) -> None:
    if attribution is None:
        return
    if not isinstance(attribution, dict) or len(attribution) > 16:
        raise ValueError("Animation attribution must be a compact JSON object or null")
    for key, val in attribution.items():
        if (
            not isinstance(key, str)
            or not isinstance(val, str)
            or len(key) > 64
            or len(val) > 512
            or has_unsafe_control_chars(key)
            or has_unsafe_control_chars(val)
        ):
            raise ValueError(f"Invalid animation attribution entry: {key!r}")


def validate_animation_pack(pack: dict[str, Any]) -> dict[str, Any]:
    """Validate one character-frame animation pack against the shared JSON contract."""
    if not isinstance(pack, dict):
        raise ValueError("Animation pack must be a JSON object")
    scene = _validate_pack_identity(pack)
    _validate_pack_metrics(pack, scene)
    _validate_pack_frames(pack)
    _validate_pack_attribution(pack.get("attribution"))
    return pack


def local_packs_dir(home: Path) -> Path:
    """Return the user-local directory for imported character animation packs."""
    return home / "animations" / "packs"


def _is_existing_link(path: Path) -> bool:
    try:
        return is_link(path)
    except FileNotFoundError:
        return False


def _load_pack_file(path: Path) -> list[dict[str, Any]]:
    if _is_existing_link(path):
        return []
    try:
        raw = read_regular_bytes(path, max_bytes=MAX_LOCAL_PACK_BYTES)
        loaded = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return []
    candidates = loaded if isinstance(loaded, list) else ([loaded] if isinstance(loaded, dict) else [])
    valid: list[dict[str, Any]] = []
    for entry in candidates:
        try:
            valid.append(validate_animation_pack(entry))
        except ValueError:
            continue
    return valid


def load_local_packs(home: Path | None) -> list[dict[str, Any]]:
    """Load validated user-local character packs from ``<home>/animations/packs``."""
    if home is None:
        return []
    anim_root = home / "animations"
    directory = local_packs_dir(home)
    if _is_existing_link(home) or _is_existing_link(anim_root) or _is_existing_link(directory) or not directory.is_dir():
        return []
    packs: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json"))[:MAX_LOCAL_PACKS]:
        packs.extend(_load_pack_file(path))
    return packs


def catalog(home: Path | None = None, *, scene: str | None = None) -> list[dict[str, Any]]:
    """Return all available built-in and validated user-local character animations."""
    if scene is not None and scene not in VALID_SCENES:
        raise ValueError(f"Unsupported animation scene: {scene!r}")
    items = [*BUILTIN_ANIMATIONS, *load_local_packs(home)]
    if scene is None:
        return [dict(item) for item in items]
    return [dict(item) for item in items if item["scene"] == scene]


def resolve_easter_egg_rate(
    scene: str,
    *,
    mode: str = "default",
    explicit_rate: float | None = None,
    env: Mapping[str, str] | None = None,
) -> float:
    """Resolve easter-egg probability from mode, explicit override, or env var."""
    if mode not in VALID_MODES:
        raise ValueError(f"Unsupported animation mode: {mode!r}")
    if mode in ("minimal", "off"):
        return 0.0
    if explicit_rate is not None:
        val = float(explicit_rate)
        if not math.isfinite(val):
            raise ValueError(f"Easter-egg rate must be finite: {explicit_rate!r}")
        return max(0.0, min(1.0, val))
    source_env = os.environ if env is None else env
    env_raw = source_env.get("ERGORA_EASTER_EGG_RATE")
    if env_raw is not None:
        try:
            parsed = float(env_raw)
            if math.isfinite(parsed):
                return max(0.0, min(1.0, parsed))
        except ValueError:
            pass
    if mode == "fun":
        return 0.25
    return DEFAULT_STARTUP_EASTER_EGG_RATE if scene == "startup" else DEFAULT_ACTIVITY_EASTER_EGG_RATE


def should_animate(
    *,
    is_tty: bool,
    json_mode: bool = False,
    mode: str = "default",
    env: Mapping[str, str] | None = None,
) -> bool:
    """Return True only for interactive TTY sessions where motion is explicitly allowed."""
    if json_mode or mode == "off" or not is_tty:
        return False
    source_env = os.environ if env is None else env
    if source_env.get("ERGORA_NO_ANIMATION", "").strip().lower() in {"1", "true", "yes"}:
        return False
    return source_env.get("CI", "").strip().lower() not in {"1", "true", "yes"}


def _weighted_choice(items: list[dict[str, Any]], rng: random.Random) -> dict[str, Any]:
    weights = [float(item.get("weight", 1.0)) for item in items]
    return rng.choices(items, weights=weights, k=1)[0]


def select_animation(
    scene: str = "startup",
    *,
    home: Path | None = None,
    mode: str = "default",
    rate: float | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any] | None:
    """Select one random animation for ``scene`` honoring the 90%/10% category split."""
    if scene not in VALID_SCENES:
        raise ValueError(f"Unsupported animation scene: {scene!r}")
    if mode == "off":
        return None
    items = catalog(home, scene=scene)
    if not items:
        return None
    geometry = [item for item in items if item["category"] == "geometry"]
    easter_eggs = [item for item in items if item["category"] == "easter_egg"]
    generator = rng or random.Random()
    resolved = resolve_easter_egg_rate(scene, mode=mode, explicit_rate=rate)
    use_easter_egg = bool(easter_eggs) and (not geometry or generator.random() < resolved)
    pool = easter_eggs if use_easter_egg else geometry
    return _weighted_choice(pool, generator)


def render_frame(pack: dict[str, Any], index: int = -1, *, color: bool = True) -> str:
    """Render one frame from ``pack`` in either ANSI color or plain CI-safe text."""
    frames = pack["frames_ansi"] if color else pack["frames_plain"]
    return frames[index % len(frames)]


def render_ci_banner(
    scene: str = "startup",
    *,
    home: Path | None = None,
    mode: str = "default",
    rate: float | None = None,
    seed: int | None = None,
) -> str:
    """Render a single clean, ANSI-free character banner suitable for CI logs."""
    rng = random.Random(seed) if seed is not None else random.Random()
    selected = select_animation(scene, home=home, mode=mode, rate=rate, rng=rng)
    if selected is None:
        return ""
    return selected["reduced_motion_frame"]


def _key_pressed(stdin: Any) -> bool:
    if os.name == "nt" or not hasattr(stdin, "fileno"):
        return False
    try:
        ready, _, _ = select.select([stdin], [], [], 0.0)
        return bool(ready)
    except (OSError, ValueError):
        return False


def play_startup_animation(
    stream: Any | None = None,
    *,
    stdin: Any | None = None,
    home: Path | None = None,
    mode: str = "default",
    rate: float | None = None,
) -> dict[str, Any] | None:
    """Play one fast (<= 450ms) skippable startup character animation on an interactive TTY."""
    out = sys.stdout if stream is None else stream
    inp = sys.stdin if stdin is None else stdin
    is_tty = bool(getattr(out, "isatty", lambda: False)())
    if not should_animate(is_tty=is_tty, mode=mode):
        return None
    selected = select_animation("startup", home=home, mode=mode, rate=rate)
    if selected is None:
        return None
    use_color = "NO_COLOR" not in os.environ
    frames = selected["frames_ansi"] if use_color else selected["frames_plain"]
    delay = min(MAX_STARTUP_DURATION_MS / 1000.0 / max(len(frames), 1), 1.0 / float(selected["fps"]))
    prev_lines = 0
    for idx, frame in enumerate(frames):
        if idx > 0 and _key_pressed(inp):
            break
        if prev_lines > 0:
            out.write(f"\x1b[{prev_lines}F\x1b[J")
        out.write(frame + "\n")
        out.flush()
        prev_lines = len(frame.splitlines())
        if idx < len(frames) - 1:
            time.sleep(delay)
    return selected


def animations_payload(home: Path | None = None, *, scene: str | None = None) -> dict[str, Any]:
    """Return the shared JSON animation catalog payload for CLI and Web console."""
    items = catalog(home, scene=scene)
    return {
        "schema_version": ANIMATION_SCHEMA_VERSION,
        "default_rates": {
            "startup": DEFAULT_STARTUP_EASTER_EGG_RATE,
            "activity": DEFAULT_ACTIVITY_EASTER_EGG_RATE,
        },
        "max_startup_duration_ms": MAX_STARTUP_DURATION_MS,
        "counts": {
            "total": len(items),
            "geometry": sum(1 for item in items if item["category"] == "geometry"),
            "easter_egg": sum(1 for item in items if item["category"] == "easter_egg"),
        },
        "animations": items,
    }

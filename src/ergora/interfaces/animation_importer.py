"""Local GIF, WebP, PNG, and awesome-codex-pet spritesheet to character-animation importer.

Converts user-supplied local media or user-requested community pet packs into
Ergora's dual-tier character animation JSON packs stored under
``<ergora_home>/animations/packs/``. Third-party community artwork (for example
CC BY-NC 4.0 pet sheets from ``legeling/awesome-codex-pet``) is never bundled
into Ergora's Apache-2.0 repository; attribution and license metadata are
preserved on every locally imported pack.
"""

from __future__ import annotations

import io
import json
import re
import socket
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ergora.improvement.research import URL_CONTROL_OR_WHITESPACE_RE, is_public_unicast_ip, pinned_opener
from ergora.interfaces.animations import (
    ANIMATION_SCHEMA_VERSION,
    MAX_STARTUP_DURATION_MS,
    MIN_DURATION_MS,
    VALID_CATEGORIES,
    VALID_SCENES,
    is_windows_reserved_name,
    local_packs_dir,
    strip_ansi,
    validate_animation_pack,
)
from ergora.storage.assets import is_link, read_regular_bytes, write_atomic_text
from ergora.storage.state import resolve_home

DEFAULT_CODEX_PET_REPO = "legeling/awesome-codex-pet"
DEFAULT_CODEX_PET_BASE_URL = "https://raw.githubusercontent.com/legeling/awesome-codex-pet/main"
DEFAULT_CODEX_PET_LICENSE = "CC BY-NC 4.0 (community artwork; local install only)"
ALLOWED_REMOTE_HOSTS = frozenset({"raw.githubusercontent.com"})
ALLOWED_IMAGE_SUFFIXES = frozenset({".png", ".webp", ".gif"})
MAX_IMPORT_MEDIA_BYTES = 16 * 1024 * 1024
MAX_IMAGE_PIXELS = 4_000_000
MAX_IMAGE_DIM = 4096
MAX_SCAN_FRAMES = 120
MIN_DOWNLOAD_TIMEOUT = 1
MAX_DOWNLOAD_TIMEOUT = 60
MAX_IMPORT_COLS = 48
MIN_IMPORT_COLS = 8
MAX_IMPORT_FRAMES = 24
_OBS_BG = (13, 15, 18)  # #0D0F12 Obsidian canvas
_ASCII_RAMP = " .:-=+*#%@"
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,79}\Z")
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")

# Curated verified v2 community pets from legeling/awesome-codex-pet (installed locally on demand).
CURATED_CODEX_PETS: tuple[dict[str, str], ...] = (
    {
        "slug": "riceball-maid--qishichuan",
        "name": "Steel-Bowl Maid",
        "author": "qishichuan",
        "version": "v2",
        "theme": "ai-mascot",
        "summary": "Chibi blue-haired maid wearing an iconic stainless-steel rice bowl hat",
    },
    {
        "slug": "deepseek-whalechan--qimi",
        "name": "Whale-Chan Maid",
        "author": "qimi",
        "version": "v2",
        "theme": "ai-mascot",
        "summary": "Chibi whale-themed maid mascot with expressive coding poses",
    },
    {
        "slug": "deepseek-girl--legeling",
        "name": "Deep-Blue Chibi",
        "author": "legeling",
        "version": "v2",
        "theme": "ai-mascot",
        "summary": "Blue-hair chibi companion with clean 8x11 pixel animation",
    },
    {
        "slug": "clawd--godxxy1229",
        "name": "Clawd",
        "author": "godxxy1229",
        "version": "v2",
        "theme": "ai-mascot",
        "summary": "Terminal crab mascot inspired by coding-agent companions",
    },
    {
        "slug": "codex-orb--legeling",
        "name": "Codex Orb",
        "author": "legeling",
        "version": "v2",
        "theme": "minimal-tech",
        "summary": "Minimal dark-mode geometric orb companion",
    },
    {
        "slug": "warden-codex--jorge-cuevas90003",
        "name": "Warden Codex",
        "author": "jorge-cuevas90003",
        "version": "v2",
        "theme": "minimal-tech",
        "summary": "Supervisor/guardian themed coding companion",
    },
    {
        "slug": "doubao--lyu",
        "name": "Doubao",
        "author": "lyu",
        "version": "v2",
        "theme": "ai-mascot",
        "summary": "Friendly pocket AI assistant mascot",
    },
    {
        "slug": "doubao-ivory-cardigan--wynn",
        "name": "Doubao Ivory Cardigan",
        "author": "wynn",
        "version": "v2",
        "theme": "ai-mascot",
        "summary": "Cozy ivory-cardigan assistant variant",
    },
    {
        "slug": "gpt-dragon-girl--tenghuan123",
        "name": "Dragon Coder",
        "author": "tenghuan123",
        "version": "v2",
        "theme": "ai-mascot",
        "summary": "Playful dragon-girl coding companion",
    },
    {
        "slug": "codex-dragon-girl--orient37",
        "name": "Codex Dragon",
        "author": "orient37",
        "version": "v2",
        "theme": "ai-mascot",
        "summary": "Dark-accent dragon coding mascot",
    },
    {
        "slug": "koukou-penguin--hoody",
        "name": "Pocket Penguin",
        "author": "hoody",
        "version": "v2",
        "theme": "classic-pet",
        "summary": "Nostalgic desktop penguin pet",
    },
    {
        "slug": "little-v--legeling",
        "name": "Little V",
        "author": "legeling",
        "version": "v2",
        "theme": "classic-pet",
        "summary": "Compact retro pocket buddy",
    },
    {
        "slug": "naiwa--sandytruant",
        "name": "Milk Frog",
        "author": "sandytruant",
        "version": "v2",
        "theme": "meme-pet",
        "summary": "Chill milk-frog companion with relaxed idle poses",
    },
    {
        "slug": "crt-monitor--wxy",
        "name": "CRT Monitor",
        "author": "wxy",
        "version": "v2",
        "theme": "minimal-tech",
        "summary": "Retro dark CRT monitor with live terminal face",
    },
    {
        "slug": "ai-pulse--wxy",
        "name": "AI Pulse",
        "author": "wxy",
        "version": "v2",
        "theme": "minimal-tech",
        "summary": "Minimal geometric waveform pulse mascot",
    },
    {
        "slug": "codexy--z19t",
        "name": "Codexy",
        "author": "z19t",
        "version": "v2",
        "theme": "minimal-tech",
        "summary": "Compact dark-theme assistant sprite",
    },
    {
        "slug": "jarvis-hud--zhou-jianwen",
        "name": "HUD Ring",
        "author": "zhou-jianwen",
        "version": "v2",
        "theme": "minimal-tech",
        "summary": "Minimalist HUD ring display companion",
    },
    {
        "slug": "drill-cat--qimi",
        "name": "Drill Cat",
        "author": "qimi",
        "version": "v2",
        "theme": "meme-pet",
        "summary": "Spinning meme cat companion",
    },
    {
        "slug": "capoo--lan-kehan",
        "name": "Blue Bug-Cat",
        "author": "lan-kehan",
        "version": "v2",
        "theme": "meme-pet",
        "summary": "Bouncy blue six-legged cat companion",
    },
    {
        "slug": "usachi--jack",
        "name": "Usachi",
        "author": "jack",
        "version": "v2",
        "theme": "meme-pet",
        "summary": "Energetic chibi rabbit companion",
    },
    {
        "slug": "katana-cheems--thankyou-cheems",
        "name": "Katana Doge",
        "author": "thankyou-cheems",
        "version": "v2",
        "theme": "meme-pet",
        "summary": "Stoic katana-wielding doge guardian",
    },
    {
        "slug": "hami--tat",
        "name": "Hami",
        "author": "tat",
        "version": "v2",
        "theme": "meme-pet",
        "summary": "Cheerful chibi hamster companion",
    },
    {
        "slug": "zichao-xiong--legeling",
        "name": "Bear Buddy",
        "author": "legeling",
        "version": "v2",
        "theme": "meme-pet",
        "summary": "Deadpan white bear desk companion",
    },
)

# Row mappings for awesome-codex-pet spritesheet layouts.
_V2_SCENE_ROWS: dict[str, tuple[int, int]] = {
    "startup": (0, 4),
    "idle": (0, 6),
    "working": (2, 6),
    "goal_lock": (6, 6),
    "success": (8, 6),
    "error": (9, 4),
}

_V1_SCENE_ROWS: dict[str, tuple[int, int]] = {
    "startup": (0, 4),
    "idle": (0, 6),
    "working": (2, 6),
    "goal_lock": (4, 6),
    "success": (6, 6),
    "error": (7, 4),
}

RgbaPixel = tuple[int, int, int, int]
RgbaGrid = Sequence[Sequence[RgbaPixel]]


@dataclass(frozen=True)
class PackBuildOptions:
    """Configuration for converting RGBA frames into a validated Ergora character pack."""

    anim_id: str
    title: str
    scene: str = "startup"
    category: str = "easter_egg"
    fps: float = 10.0
    weight: float = 1.0
    attribution: dict[str, str] | None = None


@dataclass(frozen=True)
class GifImportOptions:
    """Options controlling local GIF/WebP/PNG conversion."""

    scene: str = "startup"
    anim_id: str | None = None
    title: str | None = None
    category: str = "easter_egg"
    cols: int = 24
    max_frames: int = 8
    fps: float | None = None
    author: str | None = None
    license_name: str | None = None
    source_url: str | None = None


@dataclass(frozen=True)
class PetInstallOptions:
    """Options controlling remote or directory awesome-codex-pet import."""

    base_url: str = DEFAULT_CODEX_PET_BASE_URL
    cols: int = 24
    timeout: int = 20
    scenes: Sequence[str] | None = None
    slug: str | None = None


@dataclass(frozen=True)
class _SheetSlice:
    grid_cols: int
    grid_rows: int
    row_index: int
    max_frames: int
    cols: int


def curated_pet_catalog() -> list[dict[str, str]]:
    """Return the curated list of verified awesome-codex-pet community slugs."""
    return [dict(item) for item in CURATED_CODEX_PETS]


def sanitize_animation_id(raw: str) -> str:
    """Normalize arbitrary names or filenames into a safe Ergora animation pack ID."""
    cleaned = re.sub(r"[^a-z0-9._-]+", "-", raw.strip().lower()).strip(".-_")
    if not cleaned:
        cleaned = "imported-anim"
    cleaned = cleaned[:80].rstrip(".-_")
    if not cleaned or not cleaned[0].isalnum():
        cleaned = f"p-{cleaned}"[:80]
    if is_windows_reserved_name(cleaned):
        cleaned = f"pack-{cleaned}"[:80]
    if not _SLUG_RE.match(cleaned) or is_windows_reserved_name(cleaned):
        raise ValueError(f"Cannot derive a valid animation ID from {raw!r}")
    return cleaned


def parse_codex_pet_slug(spec: str) -> str:
    """Parse ``awesome-codex-pet/<slug>`` or bare ``<slug>`` and reject traversal/reserved names."""
    if "\n" in spec or "\r" in spec or "\x00" in spec:
        raise ValueError(f"Invalid awesome-codex-pet slug: {spec!r}")
    value = spec.strip()
    if value.startswith("awesome-codex-pet/"):
        value = value.removeprefix("awesome-codex-pet/")
    if (
        not value
        or "/" in value
        or "\\" in value
        or ".." in value
        or is_windows_reserved_name(value)
        or not _SLUG_RE.match(value)
    ):
        raise ValueError(f"Invalid awesome-codex-pet slug: {spec!r}")
    return value


def _validate_spritesheet_filename(sheet_rel: str) -> str:
    if (
        not isinstance(sheet_rel, str)
        or not _SAFE_FILENAME_RE.match(sheet_rel)
        or is_windows_reserved_name(sheet_rel)
        or Path(sheet_rel).suffix.lower() not in ALLOWED_IMAGE_SUFFIXES
    ):
        raise ValueError(f"Unsafe or unsupported spritesheetPath in pet.json: {sheet_rel!r}")
    return sheet_rel


def _composite(pixel: RgbaPixel, bg_rgb: tuple[int, int, int]) -> tuple[int, int, int, int]:
    r, g, b, a = pixel
    if a <= 0:
        return bg_rgb[0], bg_rgb[1], bg_rgb[2], 0
    if a >= 255:
        return r, g, b, 255
    alpha = a / 255.0
    inv = 1.0 - alpha
    return (
        round(r * alpha + bg_rgb[0] * inv),
        round(g * alpha + bg_rgb[1] * inv),
        round(b * alpha + bg_rgb[2] * inv),
        a,
    )


def _ansi_cell(
    top: tuple[int, int, int, int],
    bot: tuple[int, int, int, int],
    active: bool,
) -> tuple[str, bool]:
    tr, tg, tb, ta = top
    br, bg, bb, ba = bot
    if ta < 24 and ba < 24:
        return ("\x1b[0m " if active else " "), False
    if ta >= 24 and ba < 24:
        return f"\x1b[0m\x1b[38;2;{tr};{tg};{tb}m▀", True
    if ta < 24 and ba >= 24:
        return f"\x1b[0m\x1b[38;2;{br};{bg};{bb}m▄", True
    return f"\x1b[38;2;{tr};{tg};{tb}m\x1b[48;2;{br};{bg};{bb}m▀", True


def _trim_empty_lines(lines: list[str], *, strip_codes: bool) -> list[str]:
    def _empty(line: str) -> bool:
        return not (strip_ansi(line) if strip_codes else line).strip()

    while lines and _empty(lines[-1]):
        lines.pop()
    while lines and _empty(lines[0]):
        lines.pop(0)
    return lines


def rgba_frame_to_ansi(grid: RgbaGrid, *, bg_rgb: tuple[int, int, int] = _OBS_BG) -> str:
    """Convert a 2D RGBA pixel grid into 24-bit TrueColor Unicode half-block characters."""
    if not grid or not grid[0]:
        return ""
    height, width = len(grid), len(grid[0])
    lines: list[str] = []
    for y in range(0, height, 2):
        top_row = grid[y]
        bot_row = grid[y + 1] if y + 1 < height else [(0, 0, 0, 0)] * width
        parts: list[str] = []
        active = False
        for x in range(width):
            cell, active = _ansi_cell(_composite(top_row[x], bg_rgb), _composite(bot_row[x], bg_rgb), active)
            parts.append(cell)
        if active:
            parts.append("\x1b[0m")
        lines.append("".join(parts).rstrip())
    return "\n".join(_trim_empty_lines(lines, strip_codes=True)) or " "


def rgba_frame_to_plain(grid: RgbaGrid, *, bg_rgb: tuple[int, int, int] = _OBS_BG) -> str:
    """Convert a 2D RGBA pixel grid into pure ANSI-free ASCII luminance characters."""
    if not grid or not grid[0]:
        return ""
    height, width = len(grid), len(grid[0])
    ramp_last = len(_ASCII_RAMP) - 1
    lines: list[str] = []
    for y in range(0, height, 2):
        top_row = grid[y]
        bot_row = grid[y + 1] if y + 1 < height else [(0, 0, 0, 0)] * width
        chars: list[str] = []
        for x in range(width):
            tr, tg, tb, ta = _composite(top_row[x], bg_rgb)
            br, bg, bb, ba = _composite(bot_row[x], bg_rgb)
            if ta < 24 and ba < 24:
                chars.append(" ")
                continue
            luma = (0.2126 * (tr + br) + 0.7152 * (tg + bg) + 0.0722 * (tb + bb)) / 2.0
            chars.append(_ASCII_RAMP[max(1, min(ramp_last, round((luma / 255.0) * ramp_last)))])
        lines.append("".join(chars).rstrip())
    return "\n".join(_trim_empty_lines(lines, strip_codes=False)) or "."


def _measure_plain(frames_plain: list[str]) -> tuple[int, int]:
    cols, rows = 1, 1
    for frame in frames_plain:
        lines = frame.splitlines() or [""]
        rows = max(rows, len(lines))
        for line in lines:
            cols = max(cols, len(line))
    return cols, rows


def rgba_frames_to_pack(
    frames_rgba: Sequence[RgbaGrid],
    options: PackBuildOptions,
) -> dict[str, Any]:
    """Build and validate an Ergora dual-tier character animation pack from RGBA grids."""
    if not frames_rgba:
        raise ValueError("Cannot build an animation pack with zero frames")
    if options.scene not in VALID_SCENES:
        raise ValueError(f"Unsupported animation scene: {options.scene!r}")
    if options.category not in VALID_CATEGORIES:
        raise ValueError(f"Unsupported animation category: {options.category!r}")
    safe_id = sanitize_animation_id(options.anim_id)
    frames_ansi = [rgba_frame_to_ansi(grid) for grid in frames_rgba]
    frames_plain = [rgba_frame_to_plain(grid) for grid in frames_rgba]
    cols, rows = _measure_plain(frames_plain)
    effective_fps = max(1.0, min(30.0, float(options.fps)))
    duration_ms = max(MIN_DURATION_MS, round(len(frames_plain) * 1000.0 / effective_fps))
    if options.scene == "startup" and duration_ms > MAX_STARTUP_DURATION_MS:
        duration_ms = MAX_STARTUP_DURATION_MS
        effective_fps = round(max(effective_fps, len(frames_plain) * 1000.0 / MAX_STARTUP_DURATION_MS), 2)
    pack: dict[str, Any] = {
        "schema_version": ANIMATION_SCHEMA_VERSION,
        "id": safe_id,
        "title": options.title.strip() or safe_id,
        "scene": options.scene,
        "category": options.category,
        "weight": float(options.weight),
        "fps": effective_fps,
        "duration_ms": duration_ms,
        "cols": cols,
        "rows": rows,
        "frames_ansi": frames_ansi,
        "frames_plain": frames_plain,
        "reduced_motion_frame": frames_plain[-1],
        "attribution": options.attribution,
    }
    return validate_animation_pack(pack)


def _require_pillow() -> tuple[Any, Any]:
    try:
        from PIL import Image, ImageSequence  # pyright: ignore[reportMissingImports]
    except ModuleNotFoundError as error:
        raise ValueError(
            "Install ergora[tui] (Pillow) before importing GIF, WebP, or PNG character animations"
        ) from error
    return Image, ImageSequence


def _check_image_bounds(image: Any) -> None:
    width, height = image.size
    if width <= 0 or height <= 0 or width > MAX_IMAGE_DIM or height > MAX_IMAGE_DIM:
        raise ValueError(f"Image dimensions ({width}x{height}) exceed safety limit ({MAX_IMAGE_DIM}px)")
    if width * height > MAX_IMAGE_PIXELS:
        raise ValueError(f"Image pixel count ({width * height}) exceeds safety limit ({MAX_IMAGE_PIXELS} pixels)")


def _open_bounded_image(image_mod: Any, raw: bytes) -> Any:
    bomb_err = getattr(image_mod, "DecompressionBombError", ValueError)
    unid_err = getattr(image_mod, "UnidentifiedImageError", ValueError)
    previous_max = getattr(image_mod, "MAX_IMAGE_PIXELS", None)
    image_mod.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    try:
        img = image_mod.open(io.BytesIO(raw))
        _check_image_bounds(img)
        return img
    except (bomb_err, unid_err) as error:
        raise ValueError(f"Rejected unsafe or unreadable image: {error}") from error
    finally:
        image_mod.MAX_IMAGE_PIXELS = previous_max


def _image_to_rgba_grid(image: Any, *, cols: int) -> list[list[RgbaPixel]]:
    _check_image_bounds(image)
    clamped_cols = max(MIN_IMPORT_COLS, min(MAX_IMPORT_COLS, int(cols)))
    rgba = image.convert("RGBA")
    bbox = rgba.getbbox()
    if bbox is not None:
        rgba = rgba.crop(bbox)
    orig_w, orig_h = rgba.size
    if orig_w <= 0 or orig_h <= 0:
        return [[(0, 0, 0, 0)]]
    target_w = clamped_cols
    target_h = max(2, round(orig_h * (target_w / orig_w)))
    if target_h % 2 == 1:
        target_h += 1
    target_h = min(target_h, clamped_cols * 2)
    resample = getattr(rgba, "Resampling", None)
    if resample is not None:
        resized = rgba.resize((target_w, target_h), resample.LANCZOS)
    else:
        from PIL import Image as PilImage  # pyright: ignore[reportMissingImports]

        resized = rgba.resize((target_w, target_h), PilImage.Resampling.LANCZOS)
    pixels = list(resized.getdata())
    return [pixels[row * target_w : (row + 1) * target_w] for row in range(target_h)]


def _sample_indices(total: int, limit: int) -> list[int]:
    if total <= limit:
        return list(range(total))
    if limit <= 1:
        return [0]
    step = (total - 1) / (limit - 1)
    return [round(i * step) for i in range(limit)]


def _is_existing_link(path: Path) -> bool:
    try:
        return is_link(path)
    except FileNotFoundError:
        return False


def _check_safe_pack_ancestors(root_home: Path, directory: Path, target: Path) -> None:
    for candidate in (root_home, root_home / "animations", directory, target):
        if _is_existing_link(candidate):
            raise ValueError(f"Refusing symlinked animation pack path: {candidate}")


def write_animation_pack(home: Path | None, pack: dict[str, Any]) -> Path:
    """Validate and atomically write a character animation pack into ``<home>/animations/packs``."""
    validated = validate_animation_pack(pack)
    root_home = resolve_home(home)
    directory = local_packs_dir(root_home)
    target = directory / f"{validated['id']}.json"
    _check_safe_pack_ancestors(root_home, directory, target)
    directory.mkdir(parents=True, exist_ok=True)
    write_atomic_text(target, json.dumps(validated, ensure_ascii=False, indent=2) + "\n")
    return target


def _decode_gif_bytes(raw: bytes, *, cols: int, max_frames: int) -> tuple[list[list[list[RgbaPixel]]], list[int]]:
    image_mod, sequence_mod = _require_pillow()
    frame_cap = max(1, min(MAX_IMPORT_FRAMES, int(max_frames)))
    grids: list[list[list[RgbaPixel]]] = []
    durations: list[int] = []
    with _open_bounded_image(image_mod, raw) as img:
        total = max(1, min(int(getattr(img, "n_frames", 1) or 1), MAX_SCAN_FRAMES))
        wanted = set(_sample_indices(total, frame_cap))
        last_wanted = max(wanted)
        for idx, frame in enumerate(sequence_mod.Iterator(img)):
            if idx > last_wanted or idx >= MAX_SCAN_FRAMES:
                break
            if idx in wanted:
                grids.append(_image_to_rgba_grid(frame, cols=cols))
                durations.append(max(40, int(frame.info.get("duration", 100) or 100)))
    return grids, durations


def import_gif(
    source_path: Path,
    home: Path | None = None,
    options: GifImportOptions | None = None,
) -> dict[str, Any]:
    """Convert a local GIF, WebP, or PNG file into a dual-tier character animation pack."""
    opts = options or GifImportOptions()
    path = Path(source_path).expanduser()
    if _is_existing_link(path) or _is_existing_link(path.parent):
        raise ValueError(f"Refusing symlinked animation source path: {source_path}")
    if not path.is_file():
        raise ValueError(f"Animation source file does not exist: {source_path}")
    raw = read_regular_bytes(path, max_bytes=MAX_IMPORT_MEDIA_BYTES)
    grids, durations = _decode_gif_bytes(raw, cols=opts.cols, max_frames=opts.max_frames)
    avg_ms = sum(durations) / max(len(durations), 1)
    resolved_fps = float(opts.fps) if opts.fps is not None else round(1000.0 / avg_ms, 2)
    attribution = (
        {
            k: v
            for k, v in {
                "author": (opts.author or "").strip(),
                "license": (opts.license_name or "User local import").strip(),
                "source": (opts.source_url or path.name).strip(),
            }.items()
            if v
        }
        if (opts.author or opts.license_name or opts.source_url)
        else None
    )
    pack = rgba_frames_to_pack(
        grids,
        PackBuildOptions(
            anim_id=opts.anim_id or f"local-{path.stem}",
            title=opts.title or path.stem.replace("-", " ").replace("_", " ").title(),
            scene=opts.scene,
            category=opts.category,
            fps=resolved_fps,
            attribution=attribution,
        ),
    )
    saved_path = write_animation_pack(home, pack)
    return {"pack": pack, "path": str(saved_path)}


def _extract_spritesheet_frames(sheet: Any, spec: _SheetSlice) -> list[list[list[RgbaPixel]]]:
    _check_image_bounds(sheet)
    rgba = sheet.convert("RGBA")
    cell_w = rgba.width // spec.grid_cols
    cell_h = rgba.height // spec.grid_rows
    if cell_w <= 0 or cell_h <= 0:
        raise ValueError("Spritesheet dimensions are too small for its declared grid")
    safe_row = min(spec.row_index, spec.grid_rows - 1)
    cells: list[Any] = []
    for col_idx in range(spec.grid_cols):
        left, top = col_idx * cell_w, safe_row * cell_h
        tile = rgba.crop((left, top, left + cell_w, top + cell_h))
        if tile.getbbox() is not None:
            cells.append(tile)
    if not cells:
        return []
    sampled = [cells[idx] for idx in _sample_indices(len(cells), spec.max_frames)]
    return [_image_to_rgba_grid(tile, cols=spec.cols) for tile in sampled]


def _read_pet_metadata(root: Path, slug_override: str | None) -> tuple[dict[str, Any], str, str, str, dict[str, str]]:
    manifest_path = root / "pet.json"
    if _is_existing_link(root) or _is_existing_link(manifest_path) or not manifest_path.is_file():
        raise ValueError(f"Missing regular pet.json in {root}")
    manifest = json.loads(read_regular_bytes(manifest_path, max_bytes=262_144).decode("utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("pet.json must be a JSON object")
    submission: dict[str, Any] = {}
    submission_path = root / "submission.json"
    if submission_path.is_file() and not _is_existing_link(submission_path):
        loaded_sub = json.loads(read_regular_bytes(submission_path, max_bytes=65_536).decode("utf-8"))
        if isinstance(loaded_sub, dict):
            submission = loaded_sub
    sheet_rel = _validate_spritesheet_filename(str(manifest.get("spritesheetPath") or "spritesheet.webp"))
    pet_slug = parse_codex_pet_slug(slug_override or str(manifest.get("id") or root.name))
    pet_name = str(manifest.get("name") or submission.get("name") or pet_slug)
    attribution = {
        "author": str(submission.get("author") or manifest.get("author") or "community"),
        "license": str(submission.get("license") or manifest.get("license") or DEFAULT_CODEX_PET_LICENSE),
        "source": f"https://github.com/{DEFAULT_CODEX_PET_REPO}/tree/main/pets/{pet_slug}",
        "slug": pet_slug,
    }
    author_url = str(submission.get("authorUrl") or manifest.get("authorUrl") or "")
    if author_url:
        attribution["author_url"] = author_url
    return manifest, sheet_rel, pet_slug, pet_name, attribution


def import_codex_pet_directory(
    pet_dir: Path,
    home: Path | None = None,
    options: PetInstallOptions | None = None,
) -> dict[str, Any]:
    """Import a local ``awesome-codex-pet`` directory (``pet.json`` + spritesheet) into character packs."""
    opts = options or PetInstallOptions()
    root = Path(pet_dir).expanduser()
    manifest, sheet_rel, pet_slug, pet_name, attribution = _read_pet_metadata(root, opts.slug)
    sheet_path = root / sheet_rel
    if _is_existing_link(sheet_path) or not sheet_path.is_file():
        raise ValueError(f"Missing regular spritesheet file: {sheet_rel}")
    sheet_raw = read_regular_bytes(sheet_path, max_bytes=MAX_IMPORT_MEDIA_BYTES)

    version_num = int(manifest.get("spriteVersionNumber", 2))
    grid_rows = 9 if version_num == 1 else 11
    scene_map = _V1_SCENE_ROWS if version_num == 1 else _V2_SCENE_ROWS
    target_scenes = list(opts.scenes) if opts.scenes is not None else list(scene_map.keys())

    image_mod, _ = _require_pillow()
    installed: list[dict[str, Any]] = []
    with _open_bounded_image(image_mod, sheet_raw) as sheet:
        for scene in target_scenes:
            if scene not in scene_map:
                raise ValueError(f"Unsupported scene for pet import: {scene!r}")
            row_idx, max_frames = scene_map[scene]
            grids = _extract_spritesheet_frames(sheet, _SheetSlice(8, grid_rows, row_idx, max_frames, opts.cols))
            if not grids:
                continue
            pack = rgba_frames_to_pack(
                grids,
                PackBuildOptions(
                    anim_id=f"pet-{pet_slug}-{scene}",
                    title=f"{pet_name} ({scene})",
                    scene=scene,
                    category="easter_egg",
                    fps=10.0 if scene == "startup" else 7.0,
                    attribution=dict(attribution),
                ),
            )
            saved_path = write_animation_pack(home, pack)
            installed.append({"id": pack["id"], "scene": scene, "path": str(saved_path), "frames": len(grids)})
    if not installed:
        raise ValueError(f"Spritesheet {sheet_rel!r} contained no non-empty frames")
    return {
        "slug": pet_slug,
        "name": pet_name,
        "sprite_version": version_num,
        "attribution": attribution,
        "installed": installed,
    }


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any):
        code = args[2] if len(args) > 2 else kwargs.get("code", "3xx")
        raise ValueError(f"HTTP redirects are disabled for remote pet downloads (got {code})")


def _has_unsafe_remote_pet_path(path: str) -> bool:
    current = path
    while True:
        if ";" in current or "\\" in current or any(segment in {".", ".."} for segment in current.split("/")):
            return True
        decoded = urllib.parse.unquote(current)
        if decoded == current:
            return False
        current = decoded


def _resolve_remote_pet_url(url: str) -> tuple[urllib.parse.SplitResult, list[tuple]]:
    if not isinstance(url, str) or URL_CONTROL_OR_WHITESPACE_RE.search(url):
        raise ValueError(
            f"Remote pet download URL must target an allowed HTTPS host ({sorted(ALLOWED_REMOTE_HOSTS)}): {url!r}"
        )
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or "").lower()
    if (
        parsed.scheme != "https"
        or host not in ALLOWED_REMOTE_HOSTS
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in (None, 443)
        or parsed.query
        or parsed.fragment
        or _has_unsafe_remote_pet_path(parsed.path)
    ):
        raise ValueError(
            f"Remote pet download URL must target an allowed HTTPS host ({sorted(ALLOWED_REMOTE_HOSTS)}): {url!r}"
        )
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError as error:
        raise ValueError(f"Could not resolve remote host {host!r}: {error}") from error
    if not infos:
        raise ValueError(f"No IP addresses resolved for remote host {host!r}")
    for info in infos:
        raw_ip = info[4][0]
        if not isinstance(raw_ip, str) or not is_public_unicast_ip(raw_ip):
            raise ValueError(f"Refusing non-public IP {raw_ip!r} resolved for {host!r}")
    return parsed, infos


def validate_remote_pet_url(url: str) -> urllib.parse.SplitResult:
    """Validate the HTTPS host, port, path and public address resolution."""
    parsed, _ = _resolve_remote_pet_url(url)
    return parsed


def validate_timeout(timeout: int) -> int:
    """Validate bounded download timeout in seconds (1..60)."""
    if not isinstance(timeout, int) or isinstance(timeout, bool) or not MIN_DOWNLOAD_TIMEOUT <= timeout <= MAX_DOWNLOAD_TIMEOUT:
        raise ValueError(f"Timeout must be an integer between {MIN_DOWNLOAD_TIMEOUT} and {MAX_DOWNLOAD_TIMEOUT} seconds")
    return timeout


def _download_https_bytes(url: str, *, timeout: int, max_bytes: int) -> bytes:
    validate_timeout(timeout)
    _, addresses = _resolve_remote_pet_url(url)
    opener = pinned_opener(addresses, _NoRedirectHandler(), proxy_handler=urllib.request.ProxyHandler({}))
    request = urllib.request.Request(url, headers={"User-Agent": "Ergora-Pet-Importer/0.1"})
    try:
        with opener.open(request, timeout=timeout) as response:
            data = response.read(max_bytes + 1)
    except urllib.error.HTTPError as error:
        raise ValueError(f"Failed to download {url} (HTTP {error.code})") from error
    except urllib.error.URLError as error:
        raise ValueError(f"Network error downloading {url}: {error.reason}") from error
    if len(data) > max_bytes:
        raise ValueError(f"Downloaded asset exceeds {max_bytes} bytes: {url}")
    return data


def install_codex_pet(
    spec: str,
    home: Path | None = None,
    options: PetInstallOptions | None = None,
) -> dict[str, Any]:
    """Download one pet from ``legeling/awesome-codex-pet`` and convert it into local character packs."""
    opts = options or PetInstallOptions()
    validate_timeout(opts.timeout)
    slug = parse_codex_pet_slug(spec)
    prefix = f"{opts.base_url.rstrip('/')}/pets/{slug}"
    pet_json_bytes = _download_https_bytes(f"{prefix}/pet.json", timeout=opts.timeout, max_bytes=262_144)
    manifest = json.loads(pet_json_bytes.decode("utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError(f"Invalid pet.json downloaded for {slug!r}")
    sheet_rel = _validate_spritesheet_filename(str(manifest.get("spritesheetPath") or "spritesheet.webp"))
    sheet_bytes = _download_https_bytes(f"{prefix}/{sheet_rel}", timeout=opts.timeout, max_bytes=MAX_IMPORT_MEDIA_BYTES)
    submission_bytes: bytes | None = None
    try:
        submission_bytes = _download_https_bytes(f"{prefix}/submission.json", timeout=opts.timeout, max_bytes=65_536)
    except ValueError:
        submission_bytes = None
    with tempfile.TemporaryDirectory(prefix="ergora-pet-") as tmpdir:
        root = Path(tmpdir)
        (root / "pet.json").write_bytes(pet_json_bytes)
        (root / sheet_rel).write_bytes(sheet_bytes)
        if submission_bytes is not None:
            (root / "submission.json").write_bytes(submission_bytes)
        local_opts = PetInstallOptions(cols=opts.cols, scenes=opts.scenes, slug=slug)
        return import_codex_pet_directory(root, home, local_opts)

"""Read-only HTTP routes exposing Ergora brand, character animations, pets catalog, and keybindings."""

from __future__ import annotations

import random
from typing import Annotated

from fastapi import APIRouter, Query

from ergora.interfaces.animation_importer import (
    DEFAULT_CODEX_PET_LICENSE,
    DEFAULT_CODEX_PET_REPO,
    curated_pet_catalog,
)
from ergora.interfaces.animations import VALID_MODES, VALID_SCENES, animations_payload, select_animation
from ergora.interfaces.brand import brand_payload
from ergora.interfaces.keybindings import keybindings_payload
from ergora.storage.state import State


def build_ui_router(state: State) -> APIRouter:
    """Build read-only UI metadata routes consumed by the Obsidian Dark Web console."""
    router = APIRouter()

    @router.get("/api/ui/brand")
    def ui_brand():
        return brand_payload()

    @router.get("/api/ui/animations")
    def ui_animations(scene: str | None = None):
        if scene is not None and scene not in VALID_SCENES:
            raise ValueError(f"Unsupported animation scene: {scene!r}")
        return animations_payload(state.root, scene=scene)

    @router.get("/api/ui/animations/select")
    def ui_select_animation(
        scene: str = "startup",
        mode: str = "default",
        seed: Annotated[int | None, Query()] = None,
    ):
        if scene not in VALID_SCENES:
            raise ValueError(f"Unsupported animation scene: {scene!r}")
        if mode not in VALID_MODES:
            raise ValueError(f"Unsupported animation mode: {mode!r}")
        rng = random.Random(seed) if seed is not None else None
        selected = select_animation(scene, home=state.root, mode=mode, rng=rng)
        return {
            "scene": scene,
            "mode": mode,
            "animation": selected,
        }

    @router.get("/api/ui/pets/catalog")
    def ui_pets_catalog():
        return {
            "repository": DEFAULT_CODEX_PET_REPO,
            "license": DEFAULT_CODEX_PET_LICENSE,
            "install_command": "ergora ui pet install awesome-codex-pet/<slug>",
            "pets": curated_pet_catalog(),
        }

    @router.get("/api/ui/keybindings")
    def ui_keybindings():
        return keybindings_payload(state.root)

    return router

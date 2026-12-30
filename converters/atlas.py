#!/usr/bin/env python3
"""
Adobe Animate Texture Atlas -> PNG frame extractor

Put this script in the same folder as:
    Animation.json
    spritemap1.json + spritemap1.png
    spritemap2.json + spritemap2.png   (optional)
    spritemap3.json + spritemap3.png   (optional)
    ...

All spritemap*.json/.png pairs are loaded automatically. A single
Animation.json can reference sprites from multiple spritemaps.

Run:
    python adobe_animate_atlas_to_png.py

Output:
    converted/
        <animationname>0001.png
        <animationname>0002.png
        ...

The script understands the Adobe Animate Texture Atlas format used by
Animation.json + spritemap1.json. It resolves nested SI (symbol instances),
ASI (direct atlas sprites), timeline frame durations, loop/single-frame modes,
2D transforms, and atlas rectangles. Each output PNG is a tightly cropped
RGBA frame with transparency preserved.

Requires:
    Pillow  (pip install pillow)


======================= AI MAINTAINER GUIDE =======================
This file is intentionally documented so another AI/programmer can modify it
without having to rediscover the Adobe Animate format from scratch.

1. The three input files have different jobs:
   - Animation.json = TIMELINE/SYMBOL DATA. It says which symbol or atlas sprite
     appears on each layer, for how long, and what transform it has.
   - spritemap*.json = ATLAS METADATA. Each SPRITE entry named N gives the
     rectangle (x, y, w, h) to crop from its matching spritemap*.png.
   - spritemap*.png = THE ACTUAL PIXELS. Multiple packed RGBA textures may be
     used by one Animation.json; all of them are searched for ASI.N references.

2. Animation.json uses two important event types:
   - ASI = an ATLAS SPRITE INSTANCE. Its N value is an atlas sprite name such as
     "0", "31", etc. Its MX matrix positions/scales/rotates that atlas crop.
   - SI = a SYMBOL INSTANCE. Its SN value names another symbol in SD.S. A symbol
     can contain more SI events, so rendering is recursive.

3. Timeline frames are described by I and DU:
   - I  = starting frame index of a keyframe.
   - DU = how many timeline frames that keyframe lasts.
   - E  = the instances visible during that keyframe.
   To render an arbitrary timeline frame, find the last keyframe whose I <= frame.

4. SI playback fields matter:
   - FF = first frame to use inside the child symbol.
   - LP = playback/loop mode. LP normally loops, while SF means "single frame".
   - A child instance's local timeline advances with the parent frame, then its
     own transform MX is multiplied with the child's transforms.

5. MX uses the standard 2D affine layout [a,b,c,d,tx,ty]:
       x' = a*x + c*y + tx
       y' = b*x + d*y + ty
   Internally this script keeps that order. Pillow's AFFINE transform expects the
   inverse mapping in a DIFFERENT tuple order, so render_frame() explicitly
   reorders the inverse matrix before calling Image.transform(). This is a very
   important detail: passing [a,b,c,d,tx,ty] directly to Pillow squashes/warps the
   artwork and was the cause of the original stretched-frame bug.

6. Layer order:
   Adobe's exported layer list is treated here as front/back ordering. The
   renderer reverses the list before alpha compositing so back layers are drawn
   first and front layers are drawn last. Do not casually remove that reversal.

7. Atlas rotation:
   spritemap1.json has rotated:false/true per sprite. If rotated is true, the
   packed crop is rotated back before it is transformed into the animation.

8. Animation names MAY contain spaces in Animation.json. Those spaces MUST be
   preserved in the output PNG filename. The frame number is simply appended to
   the exact animation name. For example:
       Animation.json name: "bf right miss"
       output prefix:       "bf right miss"
       output file:         "bf right miss0001.png"
   Do NOT normalize/remove spaces from animation names. Only characters that are
   illegal in the operating system's filename are removed.
   Output files are deliberately FLAT in converted/; do not recreate
   per-animation subdirectories unless that output contract is intentionally
   changed.

9. Duplicate-frame behavior:
   The exporter compares the fully rendered RGBA image of each frame with the
   previously EXPORTED frame for that animation. If the pixels and dimensions
   are identical, it does not write another PNG. This removes duplicate frames
   created by Animate keyframe durations while preserving a later recurrence of
   the same image after a visual change.

10. Animation-name export limits:
   The exporter can intentionally stop after a small number of UNIQUE frames
   based on keywords in the Animation.json animation name. Matching is
   case-insensitive and uses substring matching:
       idle  -> 7 unique frames
       up/down/right/left -> 2 unique frames
       cry   -> 4 unique frames
       hey/cheer -> 3 unique frames
   The first matching rule wins. Importantly, these are UNIQUE-frame limits,
   not raw timeline-frame limits. The exporter may scan past duplicate timeline
   frames to find enough unique rendered images. If the animation ends before
   reaching the target, it exports whatever unique frames exist.

11. Multiple spritemaps:
   The script automatically discovers every file matching spritemap*.json in the
   script folder and requires a matching .png with the same stem. Their sprite
   tables are merged into one lookup because Animation.json uses ASI.N to refer
   to atlas sprites while the pixels themselves live in the corresponding atlas
   PNG. This lets one Animation.json combine limbs from spritemap1, spritemap2,
   etc. If the same sprite name appears in more than one atlas, the script reports
   the collision instead of silently guessing which pixels should be used.

12. Coordinate systems / cropping:
   Each primitive is transformed into common symbol space. The script computes
   the transformed corners of every primitive, creates the smallest transparent
   canvas containing them, and then composites all primitives into that canvas.

13. Performance:
   Sprites are rasterized only inside their own bounding box, transformed
   layers are cached, held frames are skipped before rendering, and animations
   are exported in parallel processes. Renderer state is per process.

If modifying this converter, preserve the distinction between SYMBOL timelines
and ATLAS sprite rectangles. Most hard-to-debug errors come from treating an
SI symbol name as if it were an atlas sprite name, or from mixing MX matrix order
with Pillow's AFFINE coefficient order.
===================== END AI MAINTAINER GUIDE =====================
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import sys
from collections import OrderedDict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from PIL import Image


# ---------------------------------------------------------------------------
# User settings
# ---------------------------------------------------------------------------
SCRIPT_DIR = Path(__file__).resolve().parent
ANIMATION_JSON = SCRIPT_DIR / "Animation.json"
# All Adobe Animate atlas pages are discovered automatically. The first page is
# normally spritemap1, but characters may also use spritemap2, spritemap3, etc.
OUTPUT_DIR = SCRIPT_DIR / "converted"

# Special internal symbol name used when Animation.json stores animation names
# directly on the master AN timeline instead of using separate SD symbols.
MASTER_AN_SYMBOL = "__AN_MASTER__"

# Add transparent pixels around every output frame.
PADDING = 2

# Pillow resampling used after affine transformations.
RESAMPLE = Image.Resampling.BICUBIC

# PNG optimization is slower. The extracted frames are already PNG and can be
# optimized later with an image optimizer if desired.
PNG_OPTIMIZE = False

# zlib level for PNG output, 0-9. PNG is lossless at every level, so this only
# trades file size for speed. 1 is fast; 6 is Pillow's default (smaller files).
PNG_COMPRESS_LEVEL = 1

# Parallel worker processes. 0 = automatic, 1 = disable multiprocessing.
# Each worker loads its own copy of the atlases, so lower this if RAM is tight.
WORKERS = 0

# Per-worker memory budget for reusing transformed sprites between frames.
LAYER_CACHE_BYTES = 256 * 1024 * 1024

# Remove consecutive duplicate rendered frames. Adobe Animate uses timeline
# frame durations (DU) heavily, so several timeline frames can intentionally
# display the exact same composite image. We export the image only once until
# the rendered pixels actually change. A frame that reappears later after a
# visual change is still exported because it can be a legitimate animation beat.
DEDUPLICATE_CONSECUTIVE_FRAMES = False  # FNF plays every timeline frame

# Optional per-animation export limits used by the FNF-style naming convention.
# The limit counts UNIQUE EXPORTED frames, not raw timeline frames. Therefore an
# animation with duplicate/held timeline frames keeps scanning until it has the
# requested number of unique rendered images (or reaches the end of its timeline).
# Matching is case-insensitive and checks whether the keyword occurs anywhere in
# the animation name. The first matching rule wins; keep this order deliberate.
#
# Examples:
#   "bf idle"       -> first 7 unique frames
#   "bf left"       -> first 2 unique frames
#   "bf right miss" -> first 2 unique frames ("right" matches)
#   "bf cry"        -> first 4 unique frames
#   "hey"           -> first 3 unique frames
#
# If an animation contains none of these keywords, all unique frames are exported.
# Exact animation names that must NOT be affected by the generic
# "left"/"right" frame limits. These animations export their entire
# timeline (still using duplicate-frame removal).
FULL_LENGTH_ANIMATIONS = {
    "danceleft",
    "danceright",
}

ANIMATION_EXPORT_LIMITS = ()  # no frame limits: export whole animations

# If True, only animations directly referenced by Animation.json's AN timeline
# are exported. This is normally what you want from a master Animate export.
# If False, every symbol in SD will be exported too.
EXPORT_MASTER_ANIMATIONS_ONLY = True

# Avoid exploding into enormous images if a malformed transform sends an object
# far away. Raise/lower this only if you know the asset intentionally does so.
MAX_FRAME_DIMENSION = 20000


# ---------------------------------------------------------------------------
# Basic math
# ---------------------------------------------------------------------------
Matrix = Tuple[float, float, float, float, float, float]
# Matrix is [a, b, c, d, tx, ty], mapping:
#   x' = a*x + c*y + tx
#   y' = b*x + d*y + ty

IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def mat_mul(m1: Matrix, m2: Matrix) -> Matrix:
    """Return m1 * m2 (apply m2, then m1)."""
    a1, b1, c1, d1, tx1, ty1 = m1
    a2, b2, c2, d2, tx2, ty2 = m2
    return (
        a1 * a2 + c1 * b2,
        b1 * a2 + d1 * b2,
        a1 * c2 + c1 * d2,
        b1 * c2 + d1 * d2,
        a1 * tx2 + c1 * ty2 + tx1,
        b1 * tx2 + d1 * ty2 + ty1,
    )


def mat_apply(m: Matrix, x: float, y: float) -> Tuple[float, float]:
    a, b, c, d, tx, ty = m
    return a * x + c * y + tx, b * x + d * y + ty


def mat_inverse(m: Matrix) -> Matrix:
    a, b, c, d, tx, ty = m
    det = a * d - b * c
    if abs(det) < 1e-12:
        raise ValueError(f"Singular transform matrix: {m}")
    inv_a = d / det
    inv_b = -b / det
    inv_c = -c / det
    inv_d = a / det
    inv_tx = -(inv_a * tx + inv_c * ty)
    inv_ty = -(inv_b * tx + inv_d * ty)
    return inv_a, inv_b, inv_c, inv_d, inv_tx, inv_ty


def parse_matrix(obj: Dict[str, Any]) -> Matrix:
    """Read Animate's MX field, with a fallback for M3D."""
    mx = obj.get("MX")
    if isinstance(mx, list) and len(mx) >= 6:
        return tuple(float(v) for v in mx[:6])  # type: ignore[return-value]

    m3d = obj.get("M3D")
    if isinstance(m3d, list) and len(m3d) >= 16:
        # Animate's 4x4 exports used by current texture-atlas exporters commonly
        # store the 2D affine values at indices 0,1,4,5,12,13.
        return (
            float(m3d[0]),
            float(m3d[1]),
            float(m3d[4]),
            float(m3d[5]),
            float(m3d[12]),
            float(m3d[13]),
        )

    return IDENTITY


# ---------------------------------------------------------------------------
# JSON helpers
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class AtlasSprite:
    name: str
    x: int
    y: int
    w: int
    h: int
    rotated: bool = False


@dataclass
class FrameState:
    start: int
    duration: int
    events: List[Dict[str, Any]]

    @property
    def end(self) -> int:
        return self.start + max(1, self.duration)


def animation_display_name(name: str) -> str:
    """Get the actual animation name from an Animate symbol path.

    Animate can store animation symbols as hierarchical paths such as:
        expo/masyunya/up
        expo/masyunya/miss up

    The exported animation identifier is only the final path component:
        up
        miss up
    """
    name = str(name).replace("\\", "/")
    return name.rsplit("/", 1)[-1].strip() or "unnamed"


def safe_filename(name: str) -> str:
    """Convert an Animation.json name into the PNG filename prefix.

    IMPORTANT: Spaces are PART OF the animation name and must be preserved.
    The output filename is the exact animation name followed immediately by
    the four-digit frame number.

    Example:
        "bf right miss" -> "bf right miss"
        final file     -> "bf right miss0001.png"

    We only remove characters that are illegal in filenames. Do NOT remove
    whitespace here: doing so changes the animation name and can break engines
    that use the exported filename as the animation identifier.
    """
    name = str(name)
    name = re.sub(r'[<>:/\\|?*\x00-\x1f]', '', name)
    return name or 'unnamed'


def load_json(path: Path) -> Dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except FileNotFoundError:
        raise FileNotFoundError(f"Missing required file: {path.name}")
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in {path.name}: {exc}")
    if not isinstance(data, dict):
        raise ValueError(f"Expected an object at the root of {path.name}")
    return data


def discover_spritemaps() -> List[Tuple[Path, Path]]:
    """Find every spritemapN.json and its matching spritemapN.png."""
    def sort_key(path: Path) -> Tuple[int, str]:
        match = re.fullmatch(r"spritemap(\d+)\.json", path.name, re.IGNORECASE)
        return (int(match.group(1)) if match else 10**9, path.name.casefold())

    json_files = sorted(
        SCRIPT_DIR.glob("spritemap*.json"),
        key=sort_key,
    )
    if not json_files:
        raise FileNotFoundError("No spritemap*.json files were found in the script folder.")

    pairs: List[Tuple[Path, Path]] = []
    for json_path in json_files:
        png_path = json_path.with_suffix(".png")
        if not png_path.exists():
            raise FileNotFoundError(
                f"{json_path.name} exists, but its matching {png_path.name} is missing."
            )
        pairs.append((json_path, png_path))
    return pairs


def build_atlas(atlas_json: Dict[str, Any]) -> Dict[str, AtlasSprite]:
    sprites: Dict[str, AtlasSprite] = {}
    for item in atlas_json.get("ATLAS", {}).get("SPRITES", []):
        raw = item.get("SPRITE") if isinstance(item, dict) else None
        if not isinstance(raw, dict):
            continue
        try:
            sprite = AtlasSprite(
                name=str(raw["name"]),
                x=int(raw["x"]),
                y=int(raw["y"]),
                w=int(raw["w"]),
                h=int(raw["h"]),
                rotated=bool(raw.get("rotated", False)),
            )
        except (KeyError, TypeError, ValueError):
            continue
        sprites[sprite.name] = sprite
    return sprites


def build_symbols(animation_json: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    symbols: Dict[str, Dict[str, Any]] = {}
    for item in animation_json.get("SD", {}).get("S", []):
        if not isinstance(item, dict) or "SN" not in item:
            continue
        symbols[str(item["SN"])] = item
    return symbols


def timeline_layers(symbol: Dict[str, Any]) -> List[Dict[str, Any]]:
    return symbol.get("TL", {}).get("L", []) if isinstance(symbol, dict) else []


def symbol_length(symbol: Dict[str, Any]) -> int:
    longest = 1
    for layer in timeline_layers(symbol):
        for fr in layer.get("FR", []):
            try:
                start = int(fr.get("I", 0))
                duration = max(1, int(fr.get("DU", 1)))
            except (TypeError, ValueError):
                continue
            longest = max(longest, start + duration)
    return longest


def active_frame(layer: Dict[str, Any], frame_index: int) -> Optional[FrameState]:
    chosen: Optional[FrameState] = None
    for fr in layer.get("FR", []):
        try:
            start = int(fr.get("I", 0))
            duration = max(1, int(fr.get("DU", 1)))
        except (TypeError, ValueError):
            continue
        if start <= frame_index:
            chosen = FrameState(start, duration, list(fr.get("E", []) or []))
        else:
            break
    return chosen


def master_animation_entries(
    master: Dict[str, Any],
) -> List[Tuple[str, str, int, int]]:
    """Return master animations as (symbol, display_name, start, duration).

    Supports both common Animation.json layouts:

    1. Labels + SI:
       A Labels layer contains the animation name and another layer contains
       an SI event pointing to an SD symbol.

    2. Direct AN timeline names:
       The root AN.TL.L[].FR[] keyframes themselves contain N values such as
       "Dance Left", "Down", "Cheer", etc. Each named keyframe is an
       animation segment of the root AN timeline.
    """
    an = master.get("AN", {})
    layers = timeline_layers(an)

    # Like the game's frame-label animations: render the MAIN timeline over each
    # label's range, so the placement on the main timeline is kept.
    named = {
        (int(fr.get("I", 0)), str(fr["N"]).strip(), max(1, int(fr.get("DU", 1))))
        for layer in layers
        for fr in layer.get("FR", []) or []
        if str(fr.get("N") or "").strip()
    }
    if named:
        return [(MASTER_AN_SYMBOL, name, start, duration) for start, name, duration in sorted(named)]

    # ---------------------------------------------------------------
    # Format 1: Labels layer + SI symbol references.
    # ---------------------------------------------------------------
    label_frames: Dict[int, str] = {}
    animation_events: Dict[int, List[str]] = {}

    for layer in layers:
        if str(layer.get("LN", "")).strip().casefold() != "labels":
            continue
        for fr in layer.get("FR", []) or []:
            if not isinstance(fr, dict):
                continue
            try:
                start = int(fr.get("I", 0))
            except (TypeError, ValueError):
                continue
            label = fr.get("N")
            if label is not None:
                label = str(label).strip()
                if label:
                    label_frames[start] = label

    for layer in layers:
        if str(layer.get("LN", "")).strip().casefold() == "labels":
            continue
        for fr in layer.get("FR", []) or []:
            if not isinstance(fr, dict):
                continue
            try:
                start = int(fr.get("I", 0))
            except (TypeError, ValueError):
                continue
            for event in fr.get("E", []) or []:
                if not isinstance(event, dict):
                    continue
                si = event.get("SI")
                if not isinstance(si, dict):
                    continue
                name = si.get("SN")
                if name is not None:
                    animation_events.setdefault(start, []).append(str(name))

    symbols = build_symbols(master)
    result: List[Tuple[str, str, int, int]] = []
    seen_symbols = set()

    for start, label_name in sorted(label_frames.items(), key=lambda item: item[0]):
        for symbol_name in animation_events.get(start, []):
            if symbol_name in seen_symbols:
                continue
            seen_symbols.add(symbol_name)

            symbol = symbols.get(symbol_name)
            duration = symbol_length(symbol) if symbol is not None else 1
            result.append((symbol_name, label_name, 0, duration))

    if result:
        return result

    # ---------------------------------------------------------------
    # Format 2: names directly on the AN timeline.
    #
    # This is the format used by the "remnants gf" example:
    #   FR[0]  N="Dance Left",  I=0,   DU=15
    #   FR[1]  N="Dance Right", I=15,  DU=15
    #   FR[2]  N="Left",        I=30,  DU=15
    #
    # The actual artwork can live on other layers at those same timeline
    # positions, so we render the root AN symbol over each named segment.
    # ---------------------------------------------------------------
    direct_result: List[Tuple[str, str, int, int]] = []
    seen_segments = set()

    for layer in layers:
        for fr in layer.get("FR", []) or []:
            if not isinstance(fr, dict):
                continue

            name = fr.get("N")
            if name is None:
                continue

            name = str(name).strip()
            if not name:
                continue

            try:
                start = int(fr.get("I", 0))
                duration = max(1, int(fr.get("DU", 1)))
            except (TypeError, ValueError):
                continue

            key = (start, name)
            if key in seen_segments:
                continue
            seen_segments.add(key)

            direct_result.append(
                (MASTER_AN_SYMBOL, name, start, duration)
            )

    if direct_result:
        direct_result.sort(key=lambda item: item[2])
        return direct_result

    # ---------------------------------------------------------------
    # Last fallback: no Labels and no direct N names.
    # ---------------------------------------------------------------
    seen = set()
    for layer in layers:
        for fr in layer.get("FR", []) or []:
            for event in fr.get("E", []) or []:
                si = event.get("SI") if isinstance(event, dict) else None
                if not isinstance(si, dict):
                    continue
                name = si.get("SN")
                if name is None:
                    continue
                name = str(name)
                if name in seen:
                    continue
                seen.add(name)
                symbol = symbols.get(name)
                duration = symbol_length(symbol) if symbol is not None else 1
                result.append((name, animation_display_name(name), 0, duration))

    return result


# ---------------------------------------------------------------------------
# Sprite extraction + composition
# ---------------------------------------------------------------------------
class Renderer:
    def __init__(
        self,
        animation_json: Dict[str, Any],
        atlas_sources: List[Tuple[Dict[str, Any], Image.Image, str]],
    ) -> None:
        self.symbols = build_symbols(animation_json)

        # Some Adobe Animate exports put all animation names directly on the
        # root AN timeline (AN.TL.L[].FR[].N) instead of creating one SD symbol
        # per animation. Treat the root AN timeline as a renderable symbol.
        master_an = animation_json.get("AN")
        if isinstance(master_an, dict):
            self.symbols[MASTER_AN_SYMBOL] = master_an

        self.atlas: Dict[str, Tuple[AtlasSprite, Image.Image, str]] = {}
        self.image_cache: Dict[str, Image.Image] = {}

        duplicate_names: Dict[str, List[str]] = {}
        for atlas_json, atlas_image, atlas_name in atlas_sources:
            atlas_table = build_atlas(atlas_json)
            image = atlas_image.convert("RGBA")
            for sprite_name, sprite in atlas_table.items():
                if sprite_name in self.atlas:
                    duplicate_names.setdefault(sprite_name, [self.atlas[sprite_name][2]])
                    duplicate_names[sprite_name].append(atlas_name)
                    continue
                self.atlas[sprite_name] = (sprite, image, atlas_name)

        if duplicate_names:
            details = "; ".join(
                f"{name}: {', '.join(dict.fromkeys(sources))}"
                for name, sources in sorted(duplicate_names.items())
            )
            raise ValueError(
                "The same atlas sprite name appears in multiple spritemaps. "
                "Animation.json only provides ASI.N, so the source atlas cannot "
                f"be determined safely. Collisions: {details}"
            )
        self.primitive_cache: Dict[Tuple[str, int], List[Tuple[Image.Image, Matrix]]] = {}
        self.visiting: List[str] = []
        self.lengths: Dict[str, int] = {}
        self.premultiplied: Dict[int, Image.Image] = {}
        self.layer_cache: OrderedDict = OrderedDict()
        self.layer_cache_bytes = 0

        missing_symbols: List[str] = []
        for symbol_name, symbol in self.symbols.items():
            for layer in timeline_layers(symbol):
                for fr in layer.get("FR", []):
                    for event in fr.get("E", []) or []:
                        si = event.get("SI") if isinstance(event, dict) else None
                        if isinstance(si, dict):
                            ref = si.get("SN")
                            if ref is not None and str(ref) not in self.symbols:
                                missing_symbols.append(str(ref))
                        asi = event.get("ASI") if isinstance(event, dict) else None
                        if isinstance(asi, dict):
                            ref = asi.get("N")
                            if ref is not None and str(ref) not in self.atlas:
                                # Do not fail here; report later so one bad event
                                # doesn't hide all of the otherwise valid output.
                                pass
        if missing_symbols:
            unique = sorted(set(missing_symbols))
            raise ValueError(
                "Animation.json references symbols that are missing from SD: "
                + ", ".join(unique[:20])
                + (" ..." if len(unique) > 20 else "")
            )

    def get_sprite_image(self, sprite_name: str) -> Image.Image:
        if sprite_name in self.image_cache:
            return self.image_cache[sprite_name]

        if sprite_name not in self.atlas:
            raise KeyError(
                f"Atlas sprite '{sprite_name}' was not found in any spritemap*.json"
            )

        meta, atlas_image, _atlas_name = self.atlas[sprite_name]
        box = (meta.x, meta.y, meta.x + meta.w, meta.y + meta.h)
        image = atlas_image.crop(box)

        if meta.rotated:
            # Atlas rotation is normally 90 degrees clockwise; undo it.
            image = image.transpose(Image.Transpose.ROTATE_90)

        self.image_cache[sprite_name] = image
        return image

    def length_of(self, symbol_name: str) -> int:
        length = self.lengths.get(symbol_name)
        if length is None:
            length = self.lengths[symbol_name] = symbol_length(self.symbols[symbol_name])
        return length

    def render_symbol(self, symbol_name: str, frame_index: int) -> List[Tuple[Image.Image, Matrix]]:
        """Return direct atlas images + transforms in symbol-local coordinates."""
        if symbol_name not in self.symbols:
            raise KeyError(f"Unknown symbol: {symbol_name}")

        # Clamp exactly as below before looking in the cache.
        duration = self.length_of(symbol_name)
        frame_index = max(0, min(frame_index, duration - 1))
        cache_key = (symbol_name, frame_index)
        cached = self.primitive_cache.get(cache_key)
        if cached is not None:
            return cached

        # Guard against genuinely cyclic symbol references.
        if symbol_name in self.visiting:
            cycle = " -> ".join(self.visiting + [symbol_name])
            raise ValueError(f"Cyclic symbol reference detected: {cycle}")

        self.visiting.append(symbol_name)
        try:
            symbol = self.symbols[symbol_name]
            primitives: List[Tuple[Image.Image, Matrix]] = []

            # Adobe Animate layer order is represented top/front first in the
            # exported timeline. Reverse it for painter's algorithm rendering.
            layers = timeline_layers(symbol)
            for layer in reversed(layers):
                fr_state = active_frame(layer, frame_index)
                if fr_state is None:
                    continue

                local_elapsed = max(0, frame_index - fr_state.start)
                for event in fr_state.events:
                    if not isinstance(event, dict):
                        continue

                    asi = event.get("ASI")
                    if isinstance(asi, dict):
                        sprite_name = str(asi.get("N", ""))
                        if sprite_name not in self.atlas:
                            raise KeyError(
                                f"Animation references atlas sprite '{sprite_name}', "
                                "but it is not in any spritemap*.json"
                            )
                        sprite = self.get_sprite_image(sprite_name)
                        primitives.append((sprite, parse_matrix(asi)))
                        continue

                    si = event.get("SI")
                    if isinstance(si, dict):
                        child_name = str(si.get("SN", ""))
                        child = self.symbols.get(child_name)
                        if child is None:
                            raise KeyError(f"Animation references unknown symbol '{child_name}'")

                        child_len = self.length_of(child_name)
                        try:
                            child_start = int(si.get("FF", 0))
                        except (TypeError, ValueError):
                            child_start = 0

                        loop_mode = str(si.get("LP", "LP") or "LP").upper()
                        if loop_mode == "SF":
                            child_frame = child_start
                        elif loop_mode in {"OP", "ONCE", "PLAYONCE"}:
                            child_frame = min(child_start + local_elapsed, child_len - 1)
                        else:
                            child_frame = (child_start + local_elapsed) % max(1, child_len)

                        parent_to_child = parse_matrix(si)
                        child_primitives = self.render_symbol(child_name, child_frame)
                        for image, child_matrix in child_primitives:
                            primitives.append((image, mat_mul(parent_to_child, child_matrix)))

            self.primitive_cache[cache_key] = primitives
            return primitives
        finally:
            self.visiting.pop()

    def frame_bounds(self, symbol_name: str, frame_index: int) -> Optional[Tuple[float, float, float, float]]:
        """Return the transformed bounds of one rendered timeline frame.

        The important distinction is that this only *measures* the frame. It does
        not crop it. Export code later unions these bounds across the entire
        animation so every exported frame shares one fixed canvas.
        """
        primitives = self.render_symbol(symbol_name, frame_index)
        if not primitives:
            return None

        bounds: Optional[Tuple[float, float, float, float]] = None
        for image, matrix in primitives:
            w, h = image.size
            corners = [
                mat_apply(matrix, 0, 0),
                mat_apply(matrix, w, 0),
                mat_apply(matrix, 0, h),
                mat_apply(matrix, w, h),
            ]
            xs = [p[0] for p in corners]
            ys = [p[1] for p in corners]
            bb = (min(xs), min(ys), max(xs), max(ys))
            if bounds is None:
                bounds = bb
            else:
                bounds = (
                    min(bounds[0], bb[0]),
                    min(bounds[1], bb[1]),
                    max(bounds[2], bb[2]),
                    max(bounds[3], bb[3]),
                )
        return bounds

    def render_frame(
        self,
        symbol_name: str,
        frame_index: int,
        fixed_bounds: Optional[Tuple[float, float, float, float]] = None,
    ) -> Image.Image:
        """Render one frame using a fixed animation-wide canvas when supplied.

        fixed_bounds is the union of all frame bounds for the current animation.
        This is what prevents per-frame cropping from making stationary limbs appear
        to move when another limb changes position or extends the bounding box.
        """
        primitives = self.render_symbol(symbol_name, frame_index)
        if not primitives:
            if fixed_bounds is None:
                return Image.new("RGBA", (1, 1), (0, 0, 0, 0))
            min_x, min_y, max_x, max_y = fixed_bounds
            min_x = math.floor(min_x) - PADDING
            min_y = math.floor(min_y) - PADDING
            max_x = math.ceil(max_x) + PADDING
            max_y = math.ceil(max_y) + PADDING
            return Image.new(
                "RGBA",
                (max(1, max_x - min_x), max(1, max_y - min_y)),
                (0, 0, 0, 0),
            )

        # When exporting animations, fixed_bounds is the UNION of all frame bounds.
        # Do not replace this with per-frame bounds: that re-centers/crops the image
        # separately on every frame and makes fixed body parts visually drift.
        if fixed_bounds is None:
            fixed_bounds = self.frame_bounds(symbol_name, frame_index)
            if fixed_bounds is None:
                return Image.new("RGBA", (1, 1), (0, 0, 0, 0))

        min_x, min_y, max_x, max_y = fixed_bounds
        min_x = math.floor(min_x) - PADDING
        min_y = math.floor(min_y) - PADDING
        max_x = math.ceil(max_x) + PADDING
        max_y = math.ceil(max_y) + PADDING

        out_w = max(1, max_x - min_x)
        out_h = max(1, max_y - min_y)
        if out_w > MAX_FRAME_DIMENSION or out_h > MAX_FRAME_DIMENSION:
            raise ValueError(
                f"Frame '{symbol_name}' frame {frame_index} would be "
                f"{out_w}x{out_h}, larger than MAX_FRAME_DIMENSION={MAX_FRAME_DIMENSION}."
            )

        output = Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0))
        offset = (float(-min_x), float(-min_y))

        # Primitives are collected in back-to-front order, so compositing them in
        # sequence preserves Animate's layer order. Each one is rasterized only
        # within its own bounding box, not across the whole canvas.
        for image, matrix in primitives:
            shifted = mat_mul(
                (1.0, 0.0, 0.0, 1.0, offset[0], offset[1]),
                matrix,
            )
            layer = self.transformed_layer(image, shifted, out_w, out_h)
            if layer is not None:
                tile, position = layer
                output.alpha_composite(tile, position)

        return output

    def transformed_layer(
        self, image: Image.Image, matrix: Matrix, out_w: int, out_h: int
    ) -> Optional[Tuple[Image.Image, Tuple[int, int]]]:
        """Return (transformed sprite, top-left position on the canvas), cached."""
        key = (id(image), matrix, out_w, out_h)
        cached = self.layer_cache.get(key)
        if cached is not None:
            self.layer_cache.move_to_end(key)
            return cached

        try:
            inv = mat_inverse(matrix)
        except ValueError:
            return None

        w, h = image.size
        corners = [mat_apply(matrix, x, y) for x, y in ((0, 0), (w, 0), (0, h), (w, h))]
        # One pixel of slack guards against rounding at the edges.
        left = max(0, math.floor(min(x for x, _ in corners)) - 1)
        top = max(0, math.floor(min(y for _, y in corners)) - 1)
        right = min(out_w, math.ceil(max(x for x, _ in corners)) + 1)
        bottom = min(out_h, math.ceil(max(y for _, y in corners)) + 1)
        if right <= left or bottom <= top:
            return None

        # transform() expects the inverse mapping from destination -> source.
        # Pillow's AFFINE tuple is (a, b, c, d, e, f) with:
        #   src_x = a*dst_x + b*dst_y + c
        #   src_y = d*dst_x + e*dst_y + f
        # Our Matrix is stored as [a, b, c, d, tx, ty], so it must be reordered.
        # c and f are also shifted because the tile starts at (left, top).
        ia, ib, ic, id_, itx, ity = inv
        pillow_inv = (
            ia, ic, itx + ia * left + ic * top,
            ib, id_, ity + ib * left + id_ * top,
        )

        # For RGBA input Pillow converts to premultiplied RGBa on every
        # transform() call. Do that conversion once per sprite instead.
        source = self.premultiplied.get(id(image))
        if source is None:
            source = self.premultiplied[id(image)] = image.convert("RGBa")

        tile = source.transform(
            (right - left, bottom - top),
            Image.Transform.AFFINE,
            pillow_inv,
            resample=RESAMPLE,
        ).convert("RGBA")

        result = (tile, (left, top))
        self.layer_cache[key] = result
        self.layer_cache_bytes += tile.width * tile.height * 4
        while self.layer_cache_bytes > LAYER_CACHE_BYTES and self.layer_cache:
            old, _ = self.layer_cache.popitem(last=False)[1]
            self.layer_cache_bytes -= old.width * old.height * 4
        return result


# ---------------------------------------------------------------------------
# Export logic
# ---------------------------------------------------------------------------
def get_animation_export_limit(animation_name: str, total_timeline_frames: int) -> int:
    """Return the number of UNIQUE frames to export for one animation.

    The matching is case-insensitive and uses substring matching exactly as the
    requested FNF naming convention describes. For example, "bf right miss"
    matches "right" and gets a 2-frame limit.

    This function returns a target count of UNIQUE frames. The export loop must
    therefore keep rendering timeline frames until it reaches this target; simply
    doing range(limit) would be wrong because the first timeline frames can be
    duplicates caused by Animate's DU/keyframe holds.
    """
    lowered = animation_name.casefold().strip()
    # Normalize the name for exact special-case matching so names such as
    # "Dance Left" become "danceleft". This must happen before the generic
    # "left"/"right" keyword rules below.
    normalized_name = re.sub(r"[^a-z0-9]+", "", lowered)

    # Dance Left / Dance Right are special FNF animation names. They contain
    # the words "left"/"right", but they are not directional sing animations.
    # Export their complete timeline instead of applying the 2-frame limit.
    if normalized_name in FULL_LENGTH_ANIMATIONS:
        return total_timeline_frames

    for keyword, limit in ANIMATION_EXPORT_LIMITS:
        if keyword in lowered:
            return min(limit, total_timeline_frames)
    return total_timeline_frames


def choose_animations(
    animation_json: Dict[str, Any],
) -> List[Tuple[str, str, int, int]]:
    symbols = build_symbols(animation_json)

    if EXPORT_MASTER_ANIMATIONS_ONLY:
        entries = master_animation_entries(animation_json)
        if entries:
            return [
                (symbol_name, animation_name, start_frame, frame_count)
                for symbol_name, animation_name, start_frame, frame_count in entries
                if symbol_name == MASTER_AN_SYMBOL or symbol_name in symbols
            ]

    return [
        (name, animation_display_name(name), 0, symbol_length(symbol))
        for name, symbol in symbols.items()
    ]


def cleanup_output(path: Path) -> None:
    if path.exists():
        # Only remove directories created for exported animation names. The top
        # level output directory is safe to recreate.
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def load_atlas_sources(
    spritemap_pairs: List[Tuple[Path, Path]],
) -> List[Tuple[Dict[str, Any], Image.Image, str]]:
    return [
        (load_json(json_path), Image.open(png_path).convert("RGBA"), json_path.name)
        for json_path, png_path in spritemap_pairs
    ]


def export_animation(
    renderer: Renderer, entry: Tuple[str, str, int, int]
) -> Tuple[List[str], int]:
    """Export one animation. Returns (log lines, number of PNGs written)."""
    name, animation_name, start_frame, segment_frame_count = entry
    log: List[str] = []

    # For normal SD-symbol animations start_frame is 0 and the count is
    # the complete symbol timeline. For direct AN-timeline animations,
    # start_frame is the named keyframe's I and segment_frame_count is DU.
    frame_count = max(1, segment_frame_count)

    prefix = safe_filename(animation_name)
    export_limit = get_animation_export_limit(animation_name, frame_count)

    log.append(
        f"[{animation_name}] frames {start_frame}-{start_frame + frame_count - 1} "
        f"({frame_count} timeline frame(s)) -> up to {export_limit} "
        f"unique frame(s)"
    )
    exported_for_animation = 0
    duplicate_count = 0
    previous_signature: Optional[Tuple[Tuple[int, int], bytes]] = None
    previous_layout: Optional[List[Tuple[int, Matrix]]] = None

    animation_bounds: Optional[Tuple[float, float, float, float]] = None
    for local_frame in range(frame_count):
        actual_frame = start_frame + local_frame
        frame_bounds = renderer.frame_bounds(name, actual_frame)
        if frame_bounds is None:
            continue
        if animation_bounds is None:
            animation_bounds = frame_bounds
        else:
            animation_bounds = (
                min(animation_bounds[0], frame_bounds[0]),
                min(animation_bounds[1], frame_bounds[1]),
                max(animation_bounds[2], frame_bounds[2]),
                max(animation_bounds[3], frame_bounds[3]),
            )

    if animation_bounds is None:
        animation_bounds = (0.0, 0.0, 1.0, 1.0)

    log.append(
        f"  -> fixed canvas bounds: "
        f"({animation_bounds[0]:.2f}, {animation_bounds[1]:.2f}) to "
        f"({animation_bounds[2]:.2f}, {animation_bounds[3]:.2f})"
    )

    for local_frame in range(frame_count):
        actual_frame = start_frame + local_frame

        # Same sprites with the same transforms means the same pixels, so a
        # held frame can be skipped without rendering it at all.
        if DEDUPLICATE_CONSECUTIVE_FRAMES:
            layout = [
                (id(image), matrix)
                for image, matrix in renderer.render_symbol(name, actual_frame)
            ]
            if layout == previous_layout:
                duplicate_count += 1
                continue
            previous_layout = layout

        frame = renderer.render_frame(name, actual_frame, animation_bounds)
        signature = (frame.size, frame.tobytes())

        if (
            DEDUPLICATE_CONSECUTIVE_FRAMES
            and previous_signature is not None
            and signature == previous_signature
        ):
            duplicate_count += 1
            continue

        exported_for_animation += 1
        out_file = OUTPUT_DIR / f"{prefix}{exported_for_animation:04d}.png"
        frame.save(
            out_file,
            "PNG",
            optimize=PNG_OPTIMIZE,
            compress_level=PNG_COMPRESS_LEVEL,
        )
        previous_signature = signature

        if exported_for_animation >= export_limit:
            break

    if exported_for_animation:
        first_file = OUTPUT_DIR / f"{prefix}0001.png"
        last_file = OUTPUT_DIR / f"{prefix}{exported_for_animation:04d}.png"
        log.append(
            f"  -> exported {exported_for_animation} unique frame(s) "
            f"({duplicate_count} consecutive duplicate(s) skipped)"
        )
        log.append(f"     {first_file.name} ... {last_file.name}")
    else:
        log.append("  -> no frames exported")

    return log, exported_for_animation


_worker_renderer: Optional[Renderer] = None


def init_worker(spritemap_pairs: List[Tuple[Path, Path]]) -> None:
    global _worker_renderer
    _worker_renderer = Renderer(
        load_json(ANIMATION_JSON), load_atlas_sources(spritemap_pairs)
    )


def export_group(group: List[Tuple[str, str, int, int]]) -> List[Tuple[List[str], int]]:
    return [export_animation(_worker_renderer, entry) for entry in group]


def timeline_bounds(renderer: Renderer, name: str, start: int, count: int):
    """Union of the frame bounds over a range of a timeline."""
    boxes = [b for b in (renderer.frame_bounds(name, f) for f in range(start, start + count)) if b]
    if not boxes:
        return (0.0, 0.0, 1.0, 1.0)
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def write_placement(renderer: Renderer, animations) -> None:
    """
    Save where each animation's canvas sits relative to the point the game draws from:
    the top-left of the WHOLE timeline (main timeline for labels, the symbol's own otherwise).
    """
    placement = {}
    for name, animation_name, start, count in animations:
        anchor = timeline_bounds(renderer, name, 0, renderer.length_of(name))
        own = timeline_bounds(renderer, name, start, count)
        placement[safe_filename(animation_name)] = {
            "left": math.floor(own[0]) - PADDING - anchor[0],
            "top": math.floor(own[1]) - PADDING - anchor[1],
            "width": anchor[2] - anchor[0],
            "height": anchor[3] - anchor[1],
        }
    with open(OUTPUT_DIR / "placement.json", "w", encoding="utf-8") as f:
        json.dump(placement, f, indent=1)


def export_all() -> None:
    if not ANIMATION_JSON.exists():
        raise FileNotFoundError("Animation.json is missing from the script folder.")

    animation_json = load_json(ANIMATION_JSON)
    spritemap_pairs = discover_spritemaps()
    atlas_sources = load_atlas_sources(spritemap_pairs)
    # Built in the parent too, so bad input fails before converted/ is deleted.
    renderer = Renderer(animation_json, atlas_sources)

    animations = choose_animations(animation_json)
    if not animations:
        raise ValueError("No animations were found in Animation.json.")

    # Symbols named on the command line (animType "symbol") are exported too
    for wanted in sys.argv[1:]:
        for symbol_name, symbol in renderer.symbols.items():
            if symbol_name.replace("/", "") == wanted.replace("/", ""):
                animations.append((symbol_name, wanted, 0, symbol_length(symbol)))
                break

    cleanup_output(OUTPUT_DIR)
    write_placement(renderer, animations)

    print(f"Found {len(animations)} animation(s).")
    print(f"Found {len(spritemap_pairs)} spritemap(s):")
    for atlas_json_path, atlas_png_path in spritemap_pairs:
        with Image.open(atlas_png_path) as atlas_image:
            print(f"  - {atlas_json_path.name} + {atlas_png_path.name}: {atlas_image.width}x{atlas_image.height} RGBA")
    print()

    # Animations sharing an output prefix write the same files, so they must run
    # in order within one worker.
    groups: Dict[str, List[Tuple[str, str, int, int]]] = {}
    for entry in animations:
        groups.setdefault(safe_filename(entry[1]).casefold(), []).append(entry)

    # Windows allows at most 61 workers; more than 8 rarely pays for the RAM.
    workers = min(WORKERS or min(os.cpu_count() or 1, 8), len(groups), 61)

    total_frames = 0

    def report(results: Iterable[Tuple[List[str], int]]) -> None:
        nonlocal total_frames
        for log, count in results:
            print("\n".join(log), flush=True)
            total_frames += count

    if workers <= 1:
        for group in groups.values():
            report(export_animation(renderer, entry) for entry in group)
    else:
        print(f"Using {workers} worker processes.\n")
        with ProcessPoolExecutor(
            max_workers=workers,
            initializer=init_worker,
            initargs=(spritemap_pairs,),
        ) as pool:
            for results in pool.map(export_group, groups.values()):
                report(results)

    print()
    print(f"Done. Exported {total_frames} PNG frame(s) to:")
    print(f"  {OUTPUT_DIR}")


def main() -> int:
    try:
        export_all()
        return 0
    except KeyboardInterrupt:
        print("\nCancelled.")
        return 130
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

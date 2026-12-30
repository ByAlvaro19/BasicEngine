# Import required modules for file handling, JSON parsing, image manipulation, XML processing, and subprocess management
import json
import os
import glob
import colorsys
import hashlib
import re
import math
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from PIL import Image

# Disable PIL image size limit to allow processing large spritesheets without memory crashes
Image.MAX_IMAGE_PIXELS = None

# Set target directory paths for characters and outputs
DATA_DIR = os.path.join("data", "characters")
GAMEPLAY_CHARS_DIR = os.path.join("gameplay", "characters")  # Newer character folder layout: gameplay/characters/<char>/<json>
OUTPUT_DIR = "extractedcharactersdata"
OUTPUT_FRAMES_DIR = "extractedcharacters"

# Values measured from FNF Basic Engine V1.9
POSITION_DIVISOR = 8 / 3   # FNF pixels per engine unit (0.375), must match stages.py
BASE_CHARACTER_SIZE = 90   # engine size of a scale-1 character with full-resolution art
# A stage position is the CENTRE of a character this tall (FNF pixels); must match stages.py
REFERENCE_HEIGHTS = {"gf": 648, "other": 412}
# Characters whose name starts with one of these are used in the player (boyfriend) slot
PLAYER_PREFIXES = ("bf",)

# Costume files written for the character being processed
EXPORTED = set()
# filename -> (left, top, box width, box height): where the canvas sits, in art pixels,
# inside the box the game draws from
PLACEMENT = {}


def scratch_units_per_pixel(width, height):
    """
    Stage units covered by one pixel of an uploaded PNG at 100% size.
    Mirrors Scratch's bitmap import: images up to 480x360 show 1:1, images up to 960x720
    show at half size, and anything bigger is first shrunk to fit 960x720.
    """
    if width <= 480 and height <= 360:
        return 1.0
    return 0.5 * min(1.0, 960 / width, 720 / height)


def find_first_costume(costume_name):
    """Returns the filename of the first exported frame belonging to a costume name, or None."""
    if not costume_name or not os.path.isdir(OUTPUT_FRAMES_DIR):
        return None
    pattern = re.compile(re.escape(costume_name) + r"[ _\-]?\d*\.png", re.IGNORECASE)
    matches = [f for f in os.listdir(OUTPUT_FRAMES_DIR) if pattern.fullmatch(f)]
    return min(matches, key=_natural_sort_key) if matches else None


def get_scratch_center(anim, costume_name, size_percent):
    """
    Where this animation's costume centre sits, in stage units, measured from the game's
    sprite corner (x right, y up). Returns None if the costume image can't be found.

    The game draws the frame's top-left corner at (corner - offsets), y pointing down.
    Scratch places the costume's centre instead, y pointing up.
    """
    filename = find_first_costume(costume_name)
    if not filename:
        return None

    with Image.open(os.path.join(OUTPUT_FRAMES_DIR, filename)) as img:
        width, height = img.size

    resize = COSTUME_RESIZE.get(filename, 1.0)
    offset_x, offset_y = anim.get("offsets") or [0, 0]

    # Stage units per pixel of the ORIGINAL art
    unit = resize * scratch_units_per_pixel(width, height) * size_percent / 100.0

    center_x = (width / resize / 2 - offset_x) * unit
    center_y = -(height / resize / 2 - offset_y) * unit
    return center_x, center_y


def find_first_costume(costume_name):
    """Returns the first frame exported in this run for a costume name, or None."""
    if not costume_name:
        return None
    pattern = re.compile(re.escape(costume_name) + r"[ _\-]?\d*\.png", re.IGNORECASE)
    matches = [f for f in EXPORTED if pattern.fullmatch(f)]
    return min(matches, key=_natural_sort_key) if matches else None


def frame_size(filename):
    with Image.open(os.path.join(OUTPUT_FRAMES_DIR, filename)) as img:
        return img.size


def finish_costumes(mirror, is_pixel):
    """
    Saves every frame at FULL resolution, like the engine's own characters, padded with
    transparency to at least 362px tall so Scratch never doubles it (1 pixel = 0.5 units).
    Frames are only shrunk if too big for a costume (960x720).
    Returns (resize factor, sizes before padding).
    """
    sizes = {f: frame_size(f) for f in EXPORTED}
    if not sizes:
        return 1.0, sizes

    widest = max(w for w, _ in sizes.values())
    tallest = max(h for _, h in sizes.values())
    resize = min(1.0, 960 / widest, 720 / tallest)
    method = Image.Resampling.NEAREST if is_pixel else Image.Resampling.LANCZOS

    for filename, (w, h) in sizes.items():
        path = os.path.join(OUTPUT_FRAMES_DIR, filename)
        with Image.open(path) as img:
            out = img.convert("RGBA")
        if resize < 1:
            out = out.resize((max(1, round(w * resize)), max(1, round(h * resize))), method)
        if mirror:
            out = out.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        if out.height < 362:
            # Equal padding above and below keeps the centre where it was
            pad = (363 - out.height) // 2
            canvas = Image.new("RGBA", (out.width, out.height + 2 * pad), (0, 0, 0, 0))
            canvas.paste(out, (0, pad))
            out = canvas
        out.save(path)

    return resize, sizes


SKIPPED_ANIMATIONS = {"firstdeath", "deathloop", "deathconfirm", "raiseknife", "lowerknife", "idleknife"}
THREE_FRAME_ANIMATIONS = {"cheer", "hey", "combo50", "drop70", "combo200", "dodge"}


def is_skipped(anim_name):
    """Animations that are not converted at all."""
    name = anim_name.lower()
    return name in SKIPPED_ANIMATIONS or "-hold" in name


def frame_limit(anim_name):
    """How many different frames an animation keeps, or None for all of them."""
    name = anim_name.lower()
    if re.search(r"sing(left|down|up|right)", name):  # includes -alt and miss
        return 2
    if name in THREE_FRAME_ANIMATIONS:
        return 3
    if name in ("idle", "idle-alt"):
        return 7
    return None


def limit_frames(char_name, animations):
    """
    Deletes the frames beyond each animation's limit. Repeated pictures don't count and are
    dropped from limited animations. Frames shared by several animations keep the largest limit.
    """
    limits = {}
    for anim in animations:
        anim_name = (anim.get("anim") or anim.get("name") or "").replace("/", "")
        prefix = (anim.get("prefix") or anim.get("name") or "").replace("/", "")
        key = anim_name if _parse_frame_indices(anim) and anim_name else prefix
        limit = frame_limit(anim_name)
        if key in limits:
            previous = limits[key]
            limit = None if None in (limit, previous) else max(limit, previous)
        limits[key] = limit

    for key, limit in limits.items():
        if limit is None:
            continue
        pattern = re.compile(re.escape(f"{char_name}#{key}") + r"\d{4}\.png")
        seen = set()
        for filename in sorted((f for f in EXPORTED if pattern.fullmatch(f)), key=_natural_sort_key):
            path = os.path.join(OUTPUT_FRAMES_DIR, filename)
            with Image.open(path) as img:
                picture = (img.size, img.convert("RGBA").tobytes())
            if picture in seen or len(seen) >= limit:
                os.remove(path)
                EXPORTED.discard(filename)
                PLACEMENT.pop(filename, None)
            else:
                seen.add(picture)


SONG_DIRS = (os.path.join("data", "songs"), "songs")
# Any animation whose name contains one of these is kept even if no chart plays it
ALWAYS_KEEP = ("idle", "singleft", "singdown", "singup", "singright",
               "cheer", "hey", "combo50")


def find_played_animations():
    """
    Lower-case names of every animation any song chart plays through a PlayAnimation event.
    Returns None if no chart could be read, so that nothing gets filtered by mistake.
    """
    played, charts = set(), 0
    for song_dir in SONG_DIRS:
        for path in glob.glob(os.path.join(glob.escape(song_dir), "**", "*.json"), recursive=True):
            if "-chart" not in os.path.basename(path).lower():
                continue
            try:
                with open(path, "r", encoding="utf-8-sig") as f:
                    events = json.load(f).get("events") or []
                for event in events:
                    value = event.get("v")
                    if event.get("e") == "PlayAnimation" and isinstance(value, dict) and value.get("anim"):
                        played.add(str(value["anim"]).lower())
                charts += 1
            except Exception as e:
                print(f"  [Warning] Could not read chart '{path}': {e}")

    if not charts:
        print("[Warning] No song charts found: keeping all animations")
        return None
    print(f"Read {charts} chart(s); they play: {', '.join(sorted(played)) or 'nothing extra'}")
    return played


def is_used(anim_name, played):
    """Whether to convert an animation. Being played by a chart beats the skip list."""
    name = anim_name.lower()
    if played is not None and name in played:
        return True
    if is_skipped(name):
        return False
    # Dances: only the plain two, no variants such as -alt or -wind
    if "danceleft" in name or "danceright" in name:
        return name in ("danceleft", "danceright")
    return played is None or any(word in name for word in ALWAYS_KEEP)


def is_player_character(char_id, data):
    """Player slot according to the songs' metadata; otherwise guessed from bf name or miss animations."""
    roles = set()
    for song_dir in SONG_DIRS:
        for path in glob.glob(os.path.join(glob.escape(song_dir), "**", "*-metadata*.json"), recursive=True):
            try:
                with open(path, "r", encoding="utf-8-sig") as f:
                    chars = json.load(f)["playData"]["characters"]
                roles.update(role for role, value in chars.items() if value == char_id)
            except Exception:
                continue
    if "player" in roles:
        return True
    if roles:
        return False
    return char_id.lower().startswith(PLAYER_PREFIXES) or any(
        str(a.get("name", "")).lower() == "singleftmiss" for a in data.get("animations", []))


def get_scratch_color_from_healthbar(colors):
    """Converts RGB colors list or healthbar values into Scratch's hue spectrum scale (0-200)."""
    if not colors or len(colors) < 3:
        return "0"

    r, g, b = colors[0] / 255.0, colors[1] / 255.0, colors[2] / 255.0
    h, s, v = colorsys.rgb_to_hsv(r, g, b)

    # Map normalized HSV hue [0, 1) to Scratch's 0-200 color wheel
    scratch_color = round(h * 200) % 200
    return str(scratch_color)


def parse_xml_safely(xml_path):
    """Parses Sparrow XML atlas files while handling potential header encoding issues safely."""
    if not xml_path or not os.path.exists(xml_path):
        return None
    try:
        with open(xml_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()

        # Strip XML declaration so ElementTree doesn't choke on encoding attributes
        content = re.sub(r"<\?xml.*?\?>", "", content, flags=re.DOTALL)
        return ET.fromstring(content.strip())
    except Exception as e:
        print(f"  [Error] Failed parsing XML '{xml_path}': {e}")
        return None


def _get_extended_search_roots():
    """Returns standard search roots plus gameplay/characters and parent mod/game asset roots."""
    # Include gameplay/characters and parent directories so assets outside CWD are checked before falling back to '.'
    roots = [
        GAMEPLAY_CHARS_DIR,
        "images",
        "shared/images",
        "shared",
        "../images",
        "../../images",
        "../../../images",
        "../../../../images",
    ]
    return [r for r in roots if os.path.exists(r)]


def _dedupe_preserve_order(items):
    """Removes duplicate strings while keeping their original discovery order."""
    seen = []
    for item in items:
        if item not in seen:
            seen.append(item)
    return seen


def find_asset_files(asset_path_raw):
    """
    Locates actual PNG and XML assets across asset directories.
    Handles 'shared:characters/bf' or raw 'characters/bf' asset path formats.
    """
    clean_path = asset_path_raw.split(":")[-1]  # Strip library prefixes like 'shared:'
    clean_path = clean_path.replace("\\", "/")
    base_name = os.path.basename(clean_path).lower()

    # Check standard roots plus extended/parent asset roots so per-animation Sparrow overrides are found
    search_roots = _dedupe_preserve_order(["images", "shared/images", "shared"] + _get_extended_search_roots() + ["."])

    rel_dir = os.path.dirname(clean_path)

    for root_dir in search_roots:
        target_dir = os.path.join(root_dir, rel_dir) if rel_dir else root_dir
        if not os.path.exists(target_dir):
            continue
        try:
            actual_files = {f.lower(): f for f in os.listdir(target_dir)}
            png_key = f"{base_name}.png"
            xml_key = f"{base_name}.xml"

            if png_key in actual_files and xml_key in actual_files:
                png_path = os.path.join(target_dir, actual_files[png_key])
                xml_path = os.path.join(target_dir, actual_files[xml_key])
                return png_path, xml_path
        except Exception:
            continue

    # Recursive fallback search if asset is located in a non-standard folder
    target_file = base_name.lower()
    png_path, xml_path = None, None
    for root, _, files in os.walk("."):
        for file in files:
            base, ext = os.path.splitext(file)
            if base.lower() == target_file:
                full_p = os.path.join(root, file)
                if ext.lower() == ".png" and not png_path:
                    png_path = full_p
                elif ext.lower() == ".xml" and not xml_path:
                    xml_path = full_p

    return png_path, xml_path


def _folder_has_animation_json(folder):
    """Returns path to Animation.json inside `folder` if present, else None."""
    if not folder or not os.path.isdir(folder):
        return None
    try:
        for entry in os.listdir(folder):
            if entry.lower() == "animation.json" and os.path.isfile(os.path.join(folder, entry)):
                return os.path.join(folder, entry)
    except Exception:
        pass
    return None


def _resolve_atlas_subfolder(folder):
    """If `folder` lacks Animation.json, return the first subfolder containing Animation.json, else `folder`."""
    if not folder or not os.path.isdir(folder):
        return folder
    if _folder_has_animation_json(folder):
        return folder
    # Walk subdirectories so outer character folders like gameplay/characters/miku resolve to the inner atlas folder
    for root, dirs, _ in os.walk(folder):
        for d in sorted(dirs):
            sub_path = os.path.join(root, d)
            if _folder_has_animation_json(sub_path):
                return sub_path
    return folder


def find_asset_folder(asset_path_raw):
    """
    Locates the folder containing the character/spritesheet assets.
    Handles paths that point either to a folder (e.g., 'characters/bf') or a file base (e.g., 'characters/GF/kino').
    """
    clean_path = asset_path_raw.split(":")[-1].replace("\\", "/")
    search_roots = _dedupe_preserve_order(["images", "shared/images", "shared"] + _get_extended_search_roots())

    target_name = os.path.basename(clean_path).lower()

    for root_dir in search_roots:
        target_dir = os.path.join(root_dir, clean_path)
        if os.path.exists(target_dir) and os.path.isdir(target_dir):
            return _resolve_atlas_subfolder(target_dir)
        # Check parent folder if target_dir points to a spritesheet file base (e.g., .../kino)
        parent_dir = os.path.dirname(target_dir)
        if os.path.exists(parent_dir) and os.path.isdir(parent_dir) and parent_dir != root_dir:
            if _folder_has_animation_json(parent_dir):
                return parent_dir

    # Search gameplay/characters subfolders directly for a matching character or atlas folder containing Animation.json
    if os.path.isdir(GAMEPLAY_CHARS_DIR):
        for root, dirs, _ in os.walk(GAMEPLAY_CHARS_DIR):
            for d in sorted(dirs):
                if d.lower() == target_name:
                    candidate = os.path.join(root, d)
                    if _folder_has_animation_json(candidate) or any(
                        sub.lower().endswith(".json") for sub in os.listdir(candidate)
                    ):
                        return _resolve_atlas_subfolder(candidate)

    # Recursive fallback search by folder or base filename (avoiding '.' unless nothing else matched)
    for root, dirs, files in os.walk("."):
        for d in dirs:
            if d.lower() == target_name:
                return _resolve_atlas_subfolder(os.path.join(root, d))
        for f in files:
            base, _ = os.path.splitext(f)
            if base.lower() == target_name:
                return _resolve_atlas_subfolder(root)

    return None


def has_animation_json(asset_path_raw):
    """
    Checks the folder where the spritesheet is located for 'Animation.json' (case-insensitive).
    Returns the path to Animation.json if found, otherwise None.
    """
    if not asset_path_raw:
        return None

    clean_path = asset_path_raw.split(":")[-1].replace("\\", "/")
    search_roots = _dedupe_preserve_order(["images", "shared/images", "shared"] + _get_extended_search_roots())
    candidate_folders = []

    for root_dir in search_roots:
        target = os.path.join(root_dir, clean_path)
        if os.path.isdir(target) and target not in candidate_folders:
            candidate_folders.append(target)
        parent = os.path.dirname(target)
        if os.path.isdir(parent) and parent != root_dir and parent not in candidate_folders:
            candidate_folders.append(parent)

    # Also include the resolved asset folder as a fallback, ignoring '.' if it has no Animation.json
    resolved_folder = find_asset_folder(asset_path_raw)
    if resolved_folder and os.path.abspath(resolved_folder) != os.path.abspath(".") and resolved_folder not in candidate_folders:
        candidate_folders.append(resolved_folder)

    for folder in candidate_folders:
        found_json = _folder_has_animation_json(folder)
        if found_json:
            return found_json
        # Check nested subfolders when a character folder wraps its atlas directory
        resolved_sub = _resolve_atlas_subfolder(folder)
        if resolved_sub != folder:
            found_sub_json = _folder_has_animation_json(resolved_sub)
            if found_sub_json:
                return found_sub_json

    return None


def _parse_frame_indices(anim):
    """
    Normalizes an animation's `frameIndices` field into a list of non-negative ints.
    Returns None when omitted, empty, or invalid so callers can fall back to default slicing.
    """
    raw_indices = anim.get("frameIndices")
    if not isinstance(raw_indices, list) or not raw_indices:
        return None

    parsed = []
    for idx in raw_indices:
        try:
            val = int(idx)
            if val >= 0:
                parsed.append(val)
        except (TypeError, ValueError):
            continue
    return parsed if parsed else None


def _natural_sort_key(filename):
    """Sorts filenames like frame0, frame2, frame10 in numeric order instead of lexicographic order."""
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", filename)]


def export_atlas_frames(char_name, converted_dir, animations):
    """
    Copies the frames of the requested animations out of atlas.py's output, honouring
    `frameIndices`, and remembers each frame's placement.
    """
    os.makedirs(OUTPUT_FRAMES_DIR, exist_ok=True)

    placement_path = os.path.join(converted_dir, "placement.json")
    if not os.path.exists(placement_path):
        print("  [Error] placement.json missing: use the updated atlas.py")
        return
    with open(placement_path, "r", encoding="utf-8") as f:
        placement = json.load(f)

    converted = sorted(os.listdir(converted_dir), key=_natural_sort_key)

    for anim in animations or []:
        anim_name = (anim.get("anim") or anim.get("name") or "").replace("/", "")
        prefix = (anim.get("prefix") or anim.get("name") or "").replace("/", "")
        pattern = re.compile(re.escape(prefix) + r"\d{4}\.png")
        frames = [f for f in converted if pattern.fullmatch(f)]
        if not frames:
            print(f"  [Warning] No atlas animation called '{prefix}'")
            continue

        indices = _parse_frame_indices(anim)
        if indices:
            frames = [frames[i] for i in indices if i < len(frames)]
        key = anim_name if indices else prefix
        place = placement[prefix]

        for i, frame in enumerate(frames):
            out_name = f"{char_name}#{key}{i:04d}.png"
            shutil.copy2(os.path.join(converted_dir, frame), os.path.join(OUTPUT_FRAMES_DIR, out_name))
            EXPORTED.add(out_name)
            PLACEMENT[out_name] = (place["left"], place["top"], place["width"], place["height"])


def process_animate_atlas(char_name, asset_path_raw, animations=None):
    """
    Handles animateatlas and multianimateatlas render types by copying atlas.py to the target asset folder,
    running it, copying converted output frames to extractedcharacters/, and cleaning up.
    """
    script_dir = os.path.dirname(os.path.abspath(__file__))
    source_atlas_py = os.path.join(script_dir, "atlas.py")

    if not os.path.exists(source_atlas_py):
        print(f"  [Error] 'atlas.py' not found in script directory: {script_dir}")
        return

    target_folder = find_asset_folder(asset_path_raw)
    if not target_folder:
        # Warn instead of crashing so mixed characters (e.g. atlas base + sparrow overrides) still export remaining parts
        print(f"  [Warning] Could not locate asset folder for '{asset_path_raw}'")
        return

    print(f"  [AnimateAtlas] Found asset directory: {target_folder}")

    # Resolve absolute paths to detect when the target folder is already the script folder
    dest_atlas_py = os.path.join(target_folder, "atlas.py")
    is_same_file = os.path.abspath(source_atlas_py) == os.path.abspath(dest_atlas_py)

    # Only copy atlas.py if the destination is a different file so shutil.copy2 doesn't raise SameFileError
    if not is_same_file:
        shutil.copy2(source_atlas_py, dest_atlas_py)

    # Execute atlas.py inside the target asset directory and wait for completion
    try:
        print(f"  [AnimateAtlas] Running atlas.py in {target_folder}...")
        symbols = [a.get("prefix") or a.get("name") for a in animations or [] if a.get("animType") == "symbol"]
        subprocess.run([sys.executable, "atlas.py", *symbols], cwd=target_folder, check=True)
    except subprocess.CalledProcessError as e:
        print(f"  [Error] Execution of atlas.py failed in {target_folder}: {e}")
        # Only delete atlas.py on failure if it was copied there
        if not is_same_file and os.path.exists(dest_atlas_py):
            os.remove(dest_atlas_py)
        return

    # Move generated frame PNGs from 'converted' to extractedcharacters directory
    converted_dir = os.path.join(target_folder, "converted")
    os.makedirs(OUTPUT_FRAMES_DIR, exist_ok=True)

    if os.path.exists(converted_dir):
        export_atlas_frames(char_name, converted_dir, animations)

        # Cleanup converted folder
        shutil.rmtree(converted_dir, ignore_errors=True)
        print(f"  [AnimateAtlas] Removed temporary folder: {converted_dir}")
    else:
        print(f"  [Warning] Expected 'converted' directory not found in {target_folder}")

    # Only remove atlas.py if it was copied; never delete the original script in script_dir
    if not is_same_file and os.path.exists(dest_atlas_py):
        os.remove(dest_atlas_py)
        print(f"  [AnimateAtlas] Removed copied script: {dest_atlas_py}")


def extract_spritesheet_frames(char_name, asset_path_raw, animations):
    """
    Extracts, trims, scales, handles rotation, and saves individual animation frame PNGs based on Sparrow XMLs.
    Supports `frameIndices` per animation so multiple animations sharing a prefix get distinct frame slices.
    Returns a dictionary mapping animation prefix names to their newly exported costume frame names.
    """
    png_path, xml_path = find_asset_files(asset_path_raw)

    if not png_path or not xml_path:
        print(f"  [Warning] Could not find PNG/XML assets for path '{asset_path_raw}'")
        return {}

    root = parse_xml_safely(xml_path)
    if root is None:
        return {}

    prefix_to_costume = {}

    try:
        sheet_img = Image.open(png_path).convert("RGBA")
        os.makedirs(OUTPUT_FRAMES_DIR, exist_ok=True)

        all_subtextures = root.findall("SubTexture")

        for anim in animations:
            anim_name = (anim.get("anim") or anim.get("name") or "").replace("/", "")

            # Support Engine 'name' field fallback if 'prefix' is not explicitly present
            prefix_raw = anim.get("prefix") or anim.get("name", "")
            prefix_clean = prefix_raw.replace("/", "")

            if not prefix_raw:
                continue

            # Gather all frame entries matching the animation prefix, excluding 'dies' frames first so indices align
            matched_frames = []
            for sub in all_subtextures:
                sub_name = sub.attrib.get("name", "")
                if not sub_name.startswith(prefix_raw):
                    continue
                if "dies" in sub_name.lower():
                    print(f"  [XML] Skipping 'dies' frame: {sub_name}")
                    continue
                matched_frames.append(sub)

            if not matched_frames:
                continue

            frame_indices = _parse_frame_indices(anim)

            if frame_indices is not None:
                # Select only the requested frame indices in order; do not let 'left'/'right' caps clip custom slices
                selected_frames = []
                for idx in frame_indices:
                    if idx >= len(matched_frames):
                        print(f"  [XML] frameIndex {idx} out of range for '{anim_name}' ({len(matched_frames)} frames)")
                        continue
                    selected_frames.append(matched_frames[idx])
                frame_base_name = anim_name or prefix_clean
            else:
                selected_frames = matched_frames
                frame_base_name = prefix_clean

            first_exported_costume = None
            frame_idx = 0

            for subtexture in selected_frames:
                x = int(float(subtexture.attrib.get("x", 0)))
                y = int(float(subtexture.attrib.get("y", 0)))
                width = int(float(subtexture.attrib.get("width", 0)))
                height = int(float(subtexture.attrib.get("height", 0)))

                if width <= 0 or height <= 0:
                    continue

                is_rotated = subtexture.attrib.get("rotated", "false").lower() == "true"

                # Parse frame offset values; in Sparrow XML, frameX and frameY represent negative offsets from origin
                frame_x = abs(int(float(subtexture.attrib.get("frameX", 0))))
                frame_y = abs(int(float(subtexture.attrib.get("frameY", 0))))

                # Crop sprite region from spritesheet
                crop_box = (x, y, x + width, y + height)
                cropped_frame = sheet_img.crop(crop_box)

                # Sparrow "rotated" frames are stored on the sheet turned 90 degrees clockwise
                # (Flixel draws them with a -90 degree angle), so undo that by rotating the
                # crop 90 degrees counter-clockwise (PIL's ROTATE_90 is counter-clockwise).
                if is_rotated:
                    cropped_frame = cropped_frame.transpose(Image.Transpose.ROTATE_90)

                # Fetch full uncropped bounding dimensions from Sparrow XML or use cropped size as fallback
                cur_w, cur_h = cropped_frame.size
                frame_w = int(float(subtexture.attrib.get("frameWidth", cur_w)))
                frame_h = int(float(subtexture.attrib.get("frameHeight", cur_h)))

                # Ensure canvas accommodates offset sprite properly
                canvas_w = max(frame_w, cur_w + frame_x)
                canvas_h = max(frame_h, cur_h + frame_y)

                # Construct transparent canvas and paste cropped frame at positive offset coordinates
                full_canvas = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
                full_canvas.paste(cropped_frame, (frame_x, frame_y))

                costume_frame_name = f"{frame_base_name}{frame_idx:04d}"
                out_frame_name = f"{char_name}#{costume_frame_name}.png"
                out_frame_path = os.path.join(OUTPUT_FRAMES_DIR, out_frame_name)

                full_canvas.save(out_frame_path)
                EXPORTED.add(out_frame_name)
                PLACEMENT[out_frame_name] = (0, 0, canvas_w, canvas_h)

                if first_exported_costume is None:
                    first_exported_costume = costume_frame_name

                frame_idx += 1

            if first_exported_costume:
                prefix_to_costume[anim_name or prefix_raw] = first_exported_costume

    except Exception as e:
        print(f"  [Error] Failed extracting assets for character '{char_name}': {e}")

    return prefix_to_costume


def _get_anim_asset_path(anim, default_asset_path):
    """Resolves an animation's asset path override, falling back to the character's default path."""
    return anim.get("assetPath") or anim.get("asset") or anim.get("image") or default_asset_path


def process_character(json_path, played=None):
    """Parses character JSON files and outputs parsed text data for the Scratch engine."""
    char_name = os.path.splitext(os.path.basename(json_path))[0]
    out_path = os.path.join(OUTPUT_DIR, f"{char_name}.txt")

    if os.path.getsize(json_path) == 0:
        print(f"  [Warning] Skipping empty file: {json_path}")
        return

    try:
        with open(json_path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except Exception as e:
        print(f"  [Error] Failed reading '{json_path}': {e}")
        return

    print(f"Processing character: {char_name}")
    EXPORTED.clear()
    PLACEMENT.clear()
    if (data.get("atlasSettings") or {}).get("applyStageMatrix"):
        print("  [Warning] applyStageMatrix is not supported; this character may be misplaced")

    # Fall back sequentially through 'image', 'assetPath', or standard character name directory path
    default_asset_path = data.get("image") or data.get("assetPath") or f"characters/{char_name}"
    render_type = data.get("renderType", "").lower()

    # Check spritesheet folder for Animation.json to detect atlas animations automatically
    atlas_json_path = has_animation_json(default_asset_path)
    is_atlas = render_type in ("multianimateatlas", "animateatlas") or (atlas_json_path is not None)

    if atlas_json_path and render_type not in ("multianimateatlas", "animateatlas"):
        print(f"  [Detect] Found '{atlas_json_path}' -> treating '{char_name}' as atlas animation.")

    # Safely extract scale property, falling back to 1.0 if scale is missing or explicitly null
    raw_scale = data.get("scale")
    json_scale = float(raw_scale) if raw_scale is not None else 1.0

    # Read healthbar color or default to neutral red
    healthbar_colors = data.get("healthbar_colors", [255, 0, 0])
    scratch_color = get_scratch_color_from_healthbar(healthbar_colors)

    

    animations = [
        anim for anim in data.get("animations", [])
        if is_used(anim.get("anim") or anim.get("name") or "", played)
    ]
    if not animations:
        print(f"  [Skip] '{char_name}' has no animations that are used")
        return

    # Group animations by (asset_path, effective_render_type) so per-animation Sparrow overrides
    # and per-animation AnimateAtlas folders both get processed even on multianimateatlas characters
    grouped_anims = {}
    for anim in animations:
        anim_asset = _get_anim_asset_path(anim, default_asset_path)
        anim_render = (anim.get("renderType") or "").lower()

        if anim_render == "sparrow":
            mode = "sparrow"
        elif has_animation_json(anim_asset):
            mode = "atlas"
        elif anim_asset == default_asset_path and is_atlas:
            mode = "atlas"
        else:
            mode = "sparrow"

        grouped_anims.setdefault((anim_asset, mode), []).append(anim)

    prefix_map = {}
    for (asset_path, mode), anim_list in grouped_anims.items():
        if mode == "atlas":
            process_animate_atlas(char_name, asset_path, anim_list)
        else:
            extracted_map = extract_spritesheet_frames(char_name, asset_path, anim_list)
            prefix_map.update(extracted_map)

    limit_frames(char_name, animations)

    # The game mirrors the player slot relative to the JSON's flipX
    is_player = is_player_character(char_name, data)
    mirror = bool(data.get("flipX", False)) != is_player
    resize, sizes = finish_costumes(mirror, bool(data.get("isPixel")))

    char_size = f"{round(BASE_CHARACTER_SIZE * json_scale / resize, 2):g}"

    files = []
    for anim in animations:
        anim_name = (anim.get("anim") or anim.get("name") or "").replace("/", "")
        prefix = (anim.get("prefix") or anim.get("name") or "").replace("/", "")
        key = anim_name if _parse_frame_indices(anim) and anim_name else prefix
        filename = find_first_costume(f"{char_name}#{key}") if key else None
        if filename is None:
            print(f"  [Warning] No costume found for '{anim_name}'; writing position 0, 0")
        files.append((anim_name, filename))

    # The game measures the character's size from its idle animation
    found = {name: f for name, f in files if f}
    idle = found.get("idle") or found.get("danceLeft") or next(iter(found.values()), None)
    idle_w, idle_h = PLACEMENT[idle][2:] if idle else (0, 0)
    global_x, global_y = data.get("offsets") or [0, 0]
    reference_height = REFERENCE_HEIGHTS["gf" if char_name.lower().startswith("gf") else "other"]

    # Build compact single-item character entry:
    # {charName}|size|healthHue|animName:costumePrefix:offsetX:offsetY:fps:loop;...
    anim_entries = []
    for anim, (_, filename) in zip(animations, files):
        # Keep animation name ("anim" / "name") and spritesheet prefix ("prefix" / "name") separate
        anim_name = (anim.get("anim") or anim.get("name") or "").replace("/", "")
        prefix = (anim.get("prefix") or anim.get("name") or "").replace("/", "")

        # V-Slice default frame rate is 24 fps; engine now uses FNF FPS directly
        fps = float(anim.get("fps") or anim.get("frameRate") or 24)
        fps_str = f"{round(fps, 2) + 0:g}"

        # Loop flag: 1 if looped, 0 otherwise
        loop_flag = "1" if (anim.get("looped") or anim.get("loop")) else "0"

        # Use anim_name when frameIndices splits a shared prefix so costume names stay unique
        costume_key = anim_name if _parse_frame_indices(anim) and anim_name else prefix
        costume_name = f"{char_name}#{costume_key}" if costume_key else ""

        # Costume centre measured from the stage position (reference centre above the feet) (FNF y points down, Scratch y up)
        x_pos, y_pos = "0", "0"
        if filename:
            w, h = sizes[filename]
            anim_x, anim_y = anim.get("offsets") or [0, 0]
            left, top, box_w, _ = PLACEMENT[filename]
            center_x, center_y = left + w / 2, top + h / 2
            if mirror:  # the game mirrors inside the box, not inside each costume
                center_x = box_w - center_x
            fnf_x = global_x * (1 + json_scale) + (center_x - idle_w / 2 - anim_x) * json_scale
            fnf_y = global_y * (1 + json_scale) + (center_y - idle_h - anim_y) * json_scale + reference_height / 2
            x_pos = f"{round(fnf_x / POSITION_DIVISOR, 2) + 0:g}"
            y_pos = f"{round(-fnf_y / POSITION_DIVISOR, 2) + 0:g}"

        anim_entries.append(f"{anim_name}:{costume_name}:{x_pos}:{y_pos}:{fps_str}:{loop_flag}")

    char_entry = f"{{{char_name}}}|{char_size}|{scratch_color}|{';'.join(anim_entries)}"

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(char_entry + "\n")


def _is_atlas_support_json(json_file):
    """Returns True for AnimateAtlas internal files like Animation.json or spritemap*.json."""
    base_lower = os.path.basename(json_file).lower()
    if base_lower == "animation.json" or re.fullmatch(r"spritemap\d*\.json", base_lower):
        return True
    parent_dir = os.path.dirname(json_file)
    if _folder_has_animation_json(parent_dir) and base_lower != f"{os.path.basename(parent_dir).lower()}.json":
        return True
    return False


def find_gameplay_character_jsons(gameplay_chars_dir):
    """Finds character JSON files inside per-character subfolders of gameplay/characters."""
    # Return empty list if the newer gameplay/characters directory is not present
    if not os.path.isdir(gameplay_chars_dir):
        return []

    found_jsons = []
    # Iterate over each character subfolder inside gameplay/characters
    for char_folder in sorted(os.listdir(gameplay_chars_dir)):
        char_folder_path = os.path.join(gameplay_chars_dir, char_folder)
        if not os.path.isdir(char_folder_path):
            continue

        # Search recursively inside the character's folder for character .json files (skipping atlas internals)
        for json_file in sorted(glob.glob(os.path.join(char_folder_path, "**", "*.json"), recursive=True)):
            if os.path.isfile(json_file) and not _is_atlas_support_json(json_file):
                found_jsons.append(json_file)

    return found_jsons


def main():
    """Main execution loop finding character JSON files in 'data/characters' and 'gameplay/characters'."""
    has_data_dir = os.path.exists(DATA_DIR)
    has_gameplay_dir = os.path.exists(GAMEPLAY_CHARS_DIR)

    # Only bail out if neither the legacy directory nor the new gameplay directory exists
    if not has_data_dir and not has_gameplay_dir:
        print(f"Directory '{DATA_DIR}' not found!")
        return

    json_files = []

    # Keep the existing data/characters recursive scan for backwards compatibility with older versions
    if has_data_dir:
        for json_file in sorted(glob.glob(os.path.join(DATA_DIR, "**", "*.json"), recursive=True)):
            if os.path.isfile(json_file) and not _is_atlas_support_json(json_file):
                json_files.append(json_file)

    # Also include JSONs inside per-character subfolders under gameplay/characters
    if has_gameplay_dir:
        json_files.extend(find_gameplay_character_jsons(GAMEPLAY_CHARS_DIR))

    # Process every discovered character JSON file
    played = find_played_animations()
    for json_file in json_files:
        process_character(json_file, played)

    print("\nCharacter conversion complete.")


if __name__ == "__main__":
    main()
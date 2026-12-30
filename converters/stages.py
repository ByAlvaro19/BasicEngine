# Updated script to parse both:
#   1) Legacy V-Slice stage JSON files in data/stages/<stagename>.json
#   2) New stage folders in data/stages/<stagename>/ or gameplay/stages/<stagename>/ with a JSON and/or .hx script
# Outputs compact single-item formats for FNF Basic Engine V1.10+:
#   Stagesdata:      {stageName}|bfX:bfY:bfZ|dadX:dadY:dadZ|gfX:gfY:gfZ|camZoom|sprite1;sprite2
#     Static sprite:   costume:x:y:size:parallax:layer:opacity
#     Animated sprite: costume:x:y:size:parallax:layer:opacity:1:animType:animFrames:animSpeed
#   OtherStagesData: {stageName}|bfCamX:bfCamY:bfCamZ|dadCamX:dadCamY:dadCamZ|gfCamX:gfCamY:gfCamZ

import json
import os
import re
import xml.etree.ElementTree as ET
from PIL import Image

# Directory setup for input stage files and output folders
STAGES_DIR = os.path.join("data", "stages")          # Primary directory containing stage JSONs or stage subfolders
EXTRA_STAGES_DIR = os.path.join("gameplay", "stages")  # Additional stage subfolders directory
OUTPUT_STAGES_DIR = "extractedstages"                # Directory for extracted stage image assets
OUTPUT_DATA_DIR = "extractedstagesdata"              # Directory for stage layout metadata .txt files
OUTPUT_CAM_DIR = "extractedstagescameras"            # Directory for stage camera position .txt files

# Character positions are the CENTRE of a character this tall (FNF pixels); must match characters.py
REFERENCE_HEIGHTS = {"bf": 412, "dad": 412, "gf": 648}
# Typical real heights, used to aim the camera at each character's middle
CAMERA_HEIGHTS = {"bf": 412, "dad": 720, "gf": 648}
POSITION_DIVISOR = 8 / 3  # Scaling constant used to convert FNF coordinates into target engine space
DEFAULT_ANIM_SPEED = 24  # default FNF-style FPS for animated stage sprites
IMAGE_RESIZE = 0.5  # Extracted stage images are saved at this fraction of their original size



def fnf_to_scratch_x(fnf_x):
    """
    Converts FNF horizontal coordinate space to target engine space.
    Centers the coordinate relative to origin offset (640) and scales down.
    """
    return round((float(fnf_x) - 640.0) / POSITION_DIVISOR, 2)


def fnf_to_scratch_y(fnf_y):
    """
    Converts FNF vertical coordinate space to target engine space.
    Inverts Y-axis orientation relative to origin offset (360) and scales down.
    """
    return round((360.0 - float(fnf_y)) / POSITION_DIVISOR, 2)


def scale_image_by_resolution(img):
    """
    Applies half-scale resolution reduction (0.5x) to extracted stage images
    to optimize performance and memory footprint using LANCZOS sampling.
    """
    return img.resize(resized_dimensions(*img.size), Image.Resampling.LANCZOS)


def resized_dimensions(w, h):
    """Pixel size of an extracted image (at least 1x1)."""
    return max(1, int(w * IMAGE_RESIZE)), max(1, int(h * IMAGE_RESIZE))


def scratch_size_percent(width, height, scale, name):
    """
    Scratch sprite size that makes an image of this original size cover
    (width * scale / POSITION_DIVISOR) stage units.
    """
    if width <= 0 or height <= 0:
        print(f"  Warning: size of '{name}' is unknown, its size value will be wrong")
        return round(100 * scale, 2)

    new_w, new_h = resized_dimensions(width, height)

    # The importer keeps the PNG's pixels at bitmap resolution 2: 1 image pixel = 0.5 units at 100%
    units = 0.5

    target_width = width * scale / POSITION_DIVISOR
    percent = 100 * target_width / (new_w * units)

    return round(percent, 2)


def find_asset_files(asset_path):
    """
    Locates target texture PNG and optional Sparrow XML files across common project directories.
    Performs exact matches first, then falls back to case-insensitive recursive searches.
    """
    clean_path = str(asset_path).split(":")[-1].replace("\\", "/").lstrip("/")
    norm_path = os.path.normpath(clean_path)
    search_roots = ["images", "shared/images", "shared", "."]

    png_path = None
    xml_path = None

    # First pass: Check known search root paths directly
    for root_dir in search_roots:
        direct_png = os.path.join(root_dir, f"{norm_path}.png")
        direct_xml = os.path.join(root_dir, f"{norm_path}.xml")

        if not png_path and os.path.exists(direct_png):
            png_path = direct_png
        if not xml_path and os.path.exists(direct_xml):
            xml_path = direct_xml

    # Second pass: Fallback to recursive directory search if not found directly
    if not png_path:
        target_file = os.path.basename(norm_path).lower()
        for root, _, files in os.walk("."):
            for file in files:
                base, ext = os.path.splitext(file)
                if base.lower() == target_file:
                    full_path = os.path.join(root, file)
                    if ext.lower() == ".png" and not png_path:
                        png_path = full_path
                    elif ext.lower() == ".xml" and not xml_path:
                        xml_path = full_path

    return png_path, xml_path


def parse_hx_stage_props(hx_path):
    """
    Extracts basic sprite definitions from a Haxe (.hx) stage script when present,
    such as makeSpr(x, y, anim), Paths.getSparrowAtlas(...), and scrollFactor.set(x, y).
    """
    props = []
    if not hx_path or not os.path.exists(hx_path):
        return props

    try:
        with open(hx_path, "r", encoding="utf-8", errors="ignore") as f:
            hx_code = f.read()
    except Exception:
        return props

    # Detect default Sparrow atlas path if used in helper functions like makeSpr(..., Paths.getSparrowAtlas('...'))
    sparrow_match = re.search(
        r"getSparrowAtlas\(\s*['\"]([^'\"]+)['\"]\s*\)", hx_code
    )
    default_atlas = sparrow_match.group(1) if sparrow_match else ""

    # Track scroll factors assigned to variable names (e.g., bg.scrollFactor.set(0.2, 0.2))
    scroll_map = {}
    for s_match in re.finditer(
        r"(\w+)\s*\.scrollFactor\.set\(\s*([-\d.]+)\s*,\s*([-\d.]+)\s*\)",
        hx_code,
    ):
        var_name, sx, sy = s_match.group(1), float(s_match.group(2)), float(s_match.group(3))
        scroll_map[var_name] = [sx, sy]

    # Match assignments like: bg = makeSpr(-600, -500, 'zardysky');
    layer_idx = 1
    for m_match in re.finditer(
        r"(\w+)\s*=\s*makeSpr\(\s*([-\d.]+)\s*,\s*([-\d.]+)\s*,\s*['\"]([^'\"]*)['\"]",
        hx_code,
    ):
        var_name = m_match.group(1)
        px = float(m_match.group(2))
        py = float(m_match.group(3))
        anim_prefix = m_match.group(4)

        if default_atlas:
            prop_entry = {
                "name": f"{var_name}_{anim_prefix}" if anim_prefix else var_name,
                "assetPath": default_atlas,
                "position": [px, py],
                "scale": [1.0, 1.0],
                "scroll": scroll_map.get(var_name, [1.0, 1.0]),
                "animations": [{"name": anim_prefix, "prefix": anim_prefix, "frameRate": 24, "looped": True}],
                "zIndex": layer_idx,
            }
            props.append(prop_entry)
            layer_idx += 1

    return props


def parse_hx_flxsprites(hx_path):
    """
    Reads plain Flixel sprite code from a .hx stage script:
    new FlxSprite(x, y), loadGraphic(Paths.image(...)), frames = Paths.getSparrowAtlas(...),
    animation.addByPrefix(...), scale.set, scrollFactor.set, updateHitbox, zIndex and add().
    Only literal values are understood; the script is not executed.
    """
    if not hx_path or not os.path.exists(hx_path):
        return []

    with open(hx_path, "r", encoding="utf-8", errors="ignore") as f:
        code = f.read()

    # Remove comments while leaving quoted strings (which may contain //) intact
    code = re.sub(
        r"(\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*')|//[^\n]*|/\*.*?\*/",
        lambda m: m.group(1) or "",
        code,
        flags=re.S,
    )

    num = r"\s*(-?\d*\.?\d+)\s*"
    text = r"\s*['\"]([^'\"]+)['\"]"
    sprites = []
    current = {}  # variable name -> most recent sprite assigned to it

    for statement in re.split(r"[;{}]", code):
        created = re.search(r"(\w+)(?:\s*:\s*\w+)?\s*=\s*new\s+FlxSprite\s*\(([^)]*)\)", statement)
        if created:
            var_name = created.group(1)
            position = [0.0, 0.0]
            args = [a.strip() for a in created.group(2).split(",") if a.strip()]
            for i, arg in enumerate(args[:2]):
                try:
                    position[i] = float(arg)
                except ValueError:
                    print(f"  Warning: '{var_name}' position '{arg}' is not a number, using 0")
            current[var_name] = {
                "name": var_name,
                "assetPath": "",
                "position": position,
                "scale": [1.0, 1.0],
                "scroll": [1.0, 1.0],
                "animations": [],
                "zIndex": 0,
                "_hx_static": True,
                "_hx_hitbox": False,
                "_added": False,
            }
            sprites.append(current[var_name])

        for var_name, prop in current.items():
            v = rf"\b{re.escape(var_name)}\b"

            # add(x), stage.add(x), addBehindDad(x), insert(0, x)
            if re.search(rf"\b(?:add\w*\s*\(|insert\s*\([^,]*,)\s*{v}\s*\)", statement):
                prop["_added"] = True

            if not re.search(rf"{v}\s*[.=:]", statement):
                continue

            image = re.search(rf"\bloadGraphic\s*\(\s*Paths\.image\s*\({text}", statement)
            atlas = re.search(rf"\bgetSparrowAtlas\s*\({text}", statement)
            if image:
                prop["assetPath"], prop["_hx_static"] = image.group(1), True
            if atlas:
                prop["assetPath"], prop["_hx_static"] = atlas.group(1), False

            anim = re.search(rf"\baddByPrefix\s*\({text}\s*,{text}", statement)
            if anim:
                prop["animations"].append({"name": anim.group(1), "prefix": anim.group(2)})

            for key, pattern in (("scale", r"scale"), ("scroll", r"scrollFactor")):
                m = re.search(rf"{v}\.{pattern}\.set\s*\({num}(?:,{num})?\)", statement)
                if m:
                    prop[key] = [float(m.group(1)), float(m.group(2) or m.group(1))]

            z = re.search(rf"{v}\.zIndex\s*={num}$", statement.strip())
            if z:
                prop["zIndex"] = float(z.group(1))

            if re.search(rf"{v}\.updateHitbox\s*\(", statement):
                prop["_hx_hitbox"] = True

    return [p for p in sprites if p["assetPath"] and p["_added"]]


def get_matching_subtextures(root, anim_prefix):
    """
    Returns SubTexture elements matching anim_prefix if provided,
    otherwise returns all SubTexture elements in the XML.
    """
    all_subs = root.findall("SubTexture")
    if anim_prefix:
        matched = [
            s for s in all_subs
            if s.attrib.get("name", "").startswith(anim_prefix)
        ]
        if matched:
            return matched
    return all_subs


def parse_stage_data(stage_name, json_path, hx_path=None):
    """
    Parses a stage JSON file (supporting both V-Slice stage JSONs and subfolder data.json
    with optional .hx script) to calculate character origins, camera targets, and prop parameters.
    """
    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    # Extract global camera zoom factor (supports both cameraZoom and defaultZoom)
    zoom = data.get("cameraZoom", data.get("defaultZoom", 0.9))

    # Parse character positions and camera offsets from either V-Slice "characters" or Psych/data.json keys
    chars = data.get("characters", {})

    def extract_char_pos_and_cam(vslice_key, pos_key, cam_key, default_pos):
        if isinstance(chars, dict) and isinstance(chars.get(vslice_key), dict):
            c_obj = chars[vslice_key]
            pos = c_obj.get("position", default_pos)
            cam = c_obj.get("cameraOffsets", [0, 0])
        else:
            pos = data.get(pos_key, default_pos)
            cam = data.get(cam_key, [0, 0])
        return pos, cam

    bf_pos, cam_bf = extract_char_pos_and_cam("bf", "boyfriend", "camera_boyfriend", [770, 100])
    gf_pos, cam_gf = extract_char_pos_and_cam("gf", "girlfriend", "camera_girlfriend", [400, 130])
    opp_pos, cam_opp = extract_char_pos_and_cam("dad", "opponent", "camera_opponent", [100, 100])

    # V-Slice character positions are the FEET. characters.py output is measured from the feet too.
    def above_feet(pos, height):
        return float(pos[0]), float(pos[1]) - height / 2.0

    bf_center = above_feet(bf_pos, CAMERA_HEIGHTS["bf"])
    opp_center = above_feet(opp_pos, CAMERA_HEIGHTS["dad"])
    gf_center = above_feet(gf_pos, CAMERA_HEIGHTS["gf"])

    # The engine's in-song zoom comes from the camera data (100 = FNF zoom 1.1)
    engine_zoom = f"{round(float(zoom) / 1.1 * 100, 2):g}"

    # Camera points: character middle plus the stage's camera offsets (single-item OtherStagesData format)
    cam_groups = []
    for center, offset, cam_zoom in ((bf_center, cam_bf, engine_zoom), (opp_center, cam_opp, engine_zoom), (gf_center, cam_gf, engine_zoom)):
        cam_groups.append(
            f"{fnf_to_scratch_x(center[0] + offset[0])}:{fnf_to_scratch_y(center[1] + offset[1])}:{cam_zoom}"
        )
    cam_data = f"{{{stage_name}}}|{'|'.join(cam_groups)}"

    # Format header section containing stage name, character placements, and stage zoom
    char_groups = []
    for center in (above_feet(bf_pos, REFERENCE_HEIGHTS["bf"]), above_feet(opp_pos, REFERENCE_HEIGHTS["dad"]), above_feet(gf_pos, REFERENCE_HEIGHTS["gf"])):
        char_groups.append(f"{fnf_to_scratch_x(center[0])}:{fnf_to_scratch_y(center[1])}:0")
    cam_zoom_str = f"{round(float(zoom) / 1.1, 3):g}"  # the engine multiplies this by 110
    header_data = f"{{{stage_name}}}|{'|'.join(char_groups)}|{cam_zoom_str}"

    # Retrieve stage props from JSON, or parse from .hx if JSON has no props list
    props = list(data.get("props", []))
    if not props and hx_path:
        # makeSpr() scripts first (original behaviour), then plain FlxSprite scripts
        props = parse_hx_stage_props(hx_path) or parse_hx_flxsprites(hx_path)

    props.sort(key=lambda p: p.get("zIndex", 0))

    sprites = []
    layer_counter = 1

    # Process each prop entry into sprite configuration data
    for prop in props:
        tag = prop.get("name", f"prop_{layer_counter}")
        asset_path = prop.get("assetPath", "")
        position = prop.get("position", [0, 0])
        scale = prop.get("scale", [1.0, 1.0])
        scroll = prop.get("scroll", [1.0, 1.0])
        animations = prop.get("animations", [])

        fnf_x = float(position[0]) if len(position) > 0 else 0.0
        fnf_y = float(position[1]) if len(position) > 1 else 0.0

        # Safely extract scale numeric value (handles list or single int/float)
        if isinstance(scale, list):
            scale_x = float(scale[0]) if len(scale) > 0 else 1.0
            scale_y = float(scale[1]) if len(scale) > 1 else scale_x
        else:
            scale_x = scale_y = float(scale)

        # Scratch can't stretch or mirror a sprite with "set size", so those are reported / baked in
        if abs(abs(scale_x) - abs(scale_y)) > 0.001:
            print(f"  Warning: '{tag}' is stretched ({scale_x} x {scale_y}); using {abs(scale_x)} for both")
        flip_x = bool(prop.get("flipX", False)) != (scale_x < 0)
        flip_y = bool(prop.get("flipY", False)) != (scale_y < 0)

        # Safely extract scroll numeric value (handles list or single int/float)
        if isinstance(scroll, list):
            scroll_factor = float(scroll[0]) if len(scroll) > 0 else 1.0
        else:
            scroll_factor = float(scroll)

        # Extract animation prefix and FPS if animations are defined
        anim_prefix = ""
        anim_fps = DEFAULT_ANIM_SPEED
        if len(animations) > 0:
            anim_info = animations[0]
            anim_prefix = anim_info.get("prefix") or anim_info.get("name") or ""
            raw_fps = anim_info.get("frameRate") or anim_info.get("fps")
            if raw_fps is not None:
                try:
                    anim_fps = float(raw_fps)
                except (TypeError, ValueError):
                    anim_fps = DEFAULT_ANIM_SPEED

        # Locate image and optional animation XML on disk
        png_path, xml_path = find_asset_files(asset_path)
        width, height = 0, 0

        # loadGraphic() images are static, even if an XML with the same name exists
        is_static = prop.get("_hx_static", False)
        if is_static:
            xml_path = None
        if "_hx_static" in prop and not png_path:
            print(f"  Warning: image '{asset_path}' not found")

        # Parse subtexture dimensions from XML (filtered by anim_prefix when present)
        if xml_path and os.path.exists(xml_path):
            try:
                tree = ET.parse(xml_path)
                root = tree.getroot()
                matched_subs = get_matching_subtextures(root, anim_prefix)
                subtex = matched_subs[0] if matched_subs else root.find("SubTexture")
                if subtex is not None:
                    w_key, h_key = "width", "height"
                    if subtex.attrib.get("rotated", "false").lower() == "true":
                        w_key, h_key = "height", "width"
                    width = int(float(subtex.attrib.get("frameWidth", subtex.attrib.get(w_key, 0))))
                    height = int(float(subtex.attrib.get("frameHeight", subtex.attrib.get(h_key, 0))))
            except Exception:
                pass

        # Fallback to reading raw PNG dimensions if XML parsing is unavailable
        if (width == 0 or height == 0) and png_path and os.path.exists(png_path):
            try:
                with Image.open(png_path) as img:
                    width, height = img.size
            except Exception:
                pass

        # Calculate offset coordinates to align prop centers accurately
        # In Flixel, scale without updateHitbox() grows around the unscaled center
        center_scale_x, center_scale_y = (
            (abs(scale_x), abs(scale_y)) if prop.get("_hx_hitbox", True) else (1.0, 1.0)
        )
        adjusted_fnf_x = fnf_x + ((width * center_scale_x) / 2.0)
        adjusted_fnf_y = fnf_y + ((height * center_scale_y) / 2.0)

        # Convert calculated coordinates to target system space
        # (the engine multiplies (position - camera) by the scroll factor, so divide by it here)
        parallax = scroll_factor if abs(scroll_factor) >= 0.05 else 0.05
        scroll_factor = parallax
        scratch_x = round(fnf_to_scratch_x(adjusted_fnf_x) / parallax, 2)
        scratch_y = round(fnf_to_scratch_y(adjusted_fnf_y) / parallax, 2)

        # Spritesheets with an XML get is_animated=1, anim_mode="constant", and FNF-style FPS (default 24)
        has_xml = bool(xml_path and os.path.exists(xml_path))
        is_animated = 1 if has_xml else 0
        anim_mode = "constant" if has_xml else "beat"
        engine_speed = f"{round(anim_fps, 2) + 0:g}" if has_xml else 1

        # Read alpha (0..1) and convert to engine opacity (0..100)
        raw_alpha = prop.get("alpha", 1.0)
        try:
            alpha = max(0.0, min(1.0, float(raw_alpha if raw_alpha is not None else 1.0)))
        except (TypeError, ValueError):
            alpha = 1.0
        opacity = f"{round(alpha * 100.0, 2) + 0:g}"

        # Append prop data dictionary to sprite list
        sprites.append(
            {
                "tag": tag,
                "texture": asset_path,
                "anim_prefix": anim_prefix,
                "x": scratch_x,
                "y": scratch_y,
                "scale": round(scratch_size_percent(width, height, abs(scale_x), tag) - 50, 2),
                "flip_x": flip_x,
                "flip_y": flip_y,
                "scroll": scroll_factor,
                "layer": layer_counter,
                "opacity": opacity,
                "is_animated": is_animated,
                "anim_mode": anim_mode,
                "speed": engine_speed,
                "static": is_static,
            }
        )
        sprites[-1]["z"] = float(prop.get("zIndex", 0))
        layer_counter += 1

    def character_z(key, default):
        c_obj = chars.get(key) if isinstance(chars, dict) else None
        return float(c_obj.get("zIndex", default)) if isinstance(c_obj, dict) else default

    gf_z, dad_z, bf_z = character_z("gf", 100), character_z("dad", 200), character_z("bf", 300)
    behind, front = 0, 18
    for sprite in sorted(sprites, key=lambda item: item["z"]):
        if sprite["z"] < gf_z:
            sprite["layer"], behind = min(behind, 12), behind + 1
        elif sprite["z"] < dad_z:
            sprite["layer"] = 14
        elif sprite["z"] < bf_z:
            sprite["layer"] = 15
        else:
            sprite["layer"], front = front, front + 1

    return header_data, sprites, cam_data


def flip_image(img, sprite):
    """Mirrors an image when the stage flips the prop."""
    if sprite.get("flip_x"):
        img = img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    if sprite.get("flip_y"):
        img = img.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    return img


def extract_stage_assets(stage_name, sprites):
    """
    Extracts, trims, and saves all unique frames for each stage prop sprite
    from static PNG files or Sparrow XML spritesheets.
    Returns a dict mapping prop tag -> count of unique frames found.
    """
    extracted_info = {}
    for sprite in sprites:
        tag_key = sprite["tag"]
        texture_name = sprite["texture"]
        anim_prefix = sprite.get("anim_prefix", "")
        png_path, xml_path = find_asset_files(texture_name)
        if sprite.get("static"):
            xml_path = None

        if not png_path:
            extracted_info[tag_key] = 1
            continue

        base_tex = os.path.basename(os.path.normpath(texture_name))

        # Save single static PNG asset when no XML atlas exists
        if not xml_path:
            out_name = f"{stage_name}_{base_tex}.png"
            out_path = os.path.join(OUTPUT_STAGES_DIR, out_name)
            try:
                with Image.open(png_path) as img:
                    img_resized = flip_image(scale_image_by_resolution(img.convert("RGBA")), sprite)
                    img_resized.save(out_path)
            except Exception:
                pass
            extracted_info[tag_key] = 1
            continue

        # Extract unique frames from XML spritesheet without counting duplicates
        try:
            sheet_img = Image.open(png_path).convert("RGBA")
            tree = ET.parse(xml_path)
            root = tree.getroot()

            target_subtextures = get_matching_subtextures(root, anim_prefix)

            unique_frame_count = 0

            for subtexture in target_subtextures:
                x = int(float(subtexture.attrib.get("x", 0)))
                y = int(float(subtexture.attrib.get("y", 0)))
                width = int(float(subtexture.attrib.get("width", 0)))
                height = int(float(subtexture.attrib.get("height", 0)))

                if width <= 0 or height <= 0:
                    continue

                frame_x = abs(int(float(subtexture.attrib.get("frameX", 0))))
                frame_y = abs(int(float(subtexture.attrib.get("frameY", 0))))
                frame_w = int(float(subtexture.attrib.get("frameWidth", width)))
                frame_h = int(float(subtexture.attrib.get("frameHeight", height)))

                # Crop slice from main sheet
                cropped_frame = sheet_img.crop((x, y, x + width, y + height))
                if subtexture.attrib.get("rotated", "false").lower() == "true":
                    cropped_frame = cropped_frame.transpose(Image.Transpose.ROTATE_90)
                    width, height = height, width

                # Reconstruct full canvas according to XML frame offset
                canvas_w = max(width, frame_w)
                canvas_h = max(height, frame_h)
                full_canvas = Image.new(
                    "RGBA", (canvas_w, canvas_h), (0, 0, 0, 0)
                )
                full_canvas.paste(cropped_frame, (frame_x, frame_y))

                # Keep the whole canvas: trimming each frame would move its centre in Scratch
                normalized_frame = flip_image(scale_image_by_resolution(full_canvas), sprite)

                # Format frame output filename
                if unique_frame_count == 0:
                    out_filename = f"{stage_name}_{base_tex}.png"
                else:
                    out_filename = f"{stage_name}_{base_tex}_{unique_frame_count}.png"

                out_path = os.path.join(OUTPUT_STAGES_DIR, out_filename)
                normalized_frame.save(out_path)
                unique_frame_count += 1

            extracted_info[tag_key] = max(1, unique_frame_count)

        except Exception:
            extracted_info[tag_key] = 1

    return extracted_info


def discover_stage_entries(stages_dir, allow_top_level_jsons=True):
    """
    Collects stage targets from stage folders (<stagename>/ containing a JSON and/or .hx file),
    and optionally top-level <stagename>.json files when allow_top_level_jsons is True.
    Returns list of tuples: (stage_name, json_path, hx_path)
    """
    entries = []
    if not os.path.isdir(stages_dir):
        return entries

    for item in sorted(os.listdir(stages_dir)):
        item_path = os.path.join(stages_dir, item)

        # Legacy format: <stagename>.json directly inside stages_dir
        if allow_top_level_jsons and os.path.isfile(item_path) and item.lower().endswith(".json"):
            stage_name = os.path.splitext(item)[0]
            entries.append((stage_name, item_path, None))

        # Subfolder format: <stages_dir>/<stagename>/ containing the stage JSON (and optional .hx)
        elif os.path.isdir(item_path):
            stage_name = item
            json_files = [
                f for f in os.listdir(item_path) if f.lower().endswith(".json")
            ]
            hx_files = [
                f for f in os.listdir(item_path) if f.lower().endswith(".hx")
            ]

            chosen_json = None
            # Prefer a JSON matching the stage folder name first, then data.json, then first JSON
            for f in json_files:
                if os.path.splitext(f)[0].lower() == stage_name.lower():
                    chosen_json = os.path.join(item_path, f)
                    break
            if not chosen_json and "data.json" in [f.lower() for f in json_files]:
                for f in json_files:
                    if f.lower() == "data.json":
                        chosen_json = os.path.join(item_path, f)
                        break
            elif not chosen_json and json_files:
                chosen_json = os.path.join(item_path, sorted(json_files)[0])

            chosen_hx = os.path.join(item_path, sorted(hx_files)[0]) if hx_files else None

            if chosen_json:
                entries.append((stage_name, chosen_json, chosen_hx))

    return entries


def convert_stages():
    """
    Main controller function to iterate over all stage JSONs and stage folders in data/stages
    and stage folders in gameplay/stages, process stage structures, extract frame textures,
    and write output text files.
    """
    has_primary = os.path.exists(STAGES_DIR)
    has_extra = os.path.exists(EXTRA_STAGES_DIR)

    if not has_primary and not has_extra:
        print(f"Directory '{STAGES_DIR}' does not exist.")
        return

    # Ensure all required export directories exist
    os.makedirs(OUTPUT_STAGES_DIR, exist_ok=True)
    os.makedirs(OUTPUT_DATA_DIR, exist_ok=True)
    os.makedirs(OUTPUT_CAM_DIR, exist_ok=True)

    stage_entries = []
    if has_primary:
        stage_entries.extend(discover_stage_entries(STAGES_DIR, allow_top_level_jsons=True))
    if has_extra:
        # Only pull stage subfolders from gameplay/stages/*eachstagehasitsownfolder
        stage_entries.extend(discover_stage_entries(EXTRA_STAGES_DIR, allow_top_level_jsons=False))

    for stage_name, json_path, hx_path in stage_entries:
        print(f"Processing stage: '{stage_name}'")

        try:
            header_data, sprites, cam_data = parse_stage_data(
                stage_name, json_path, hx_path=hx_path
            )
            extracted_frames = extract_stage_assets(stage_name, sprites)

            # Build compact single-item sprite entries:
            #   Static:   costume:x:y:size:parallax:layer:opacity
            #   Animated: costume:x:y:size:parallax:layer:opacity:1:animType:animFrames:animSpeed
            sprite_entries = []
            for s in sprites:
                base_tex = os.path.basename(os.path.normpath(s["texture"]))
                sprite_name = f"{stage_name}_{base_tex}"
                unique_frames_count = extracted_frames.get(s["tag"], 1)
                base_entry = (
                    f"{sprite_name}:{s['x']}:{s['y']}:{s['scale']}:"
                    f"{s['scroll']}:{s['layer']}:{s['opacity']}"
                )

                if s["is_animated"] == 1:
                    # Subtract 1 from exported frame count for animated sprites, clamped to at least 1
                    frames_count = max(1, unique_frames_count - 1)
                    sprite_entries.append(f"{base_entry}:1:constant:{frames_count}:{s['speed']}")
                else:
                    sprite_entries.append(base_entry)

            stage_entry = f"{header_data}|{';'.join(sprite_entries)}"

            # Save stage layout data text file (single compact item)
            with open(
                os.path.join(OUTPUT_DATA_DIR, f"{stage_name}.txt"),
                "w",
                encoding="utf-8",
            ) as f:
                f.write(stage_entry + "\n")

            # Save stage camera data text file (single compact item)
            with open(
                os.path.join(OUTPUT_CAM_DIR, f"{stage_name}.txt"),
                "w",
                encoding="utf-8",
            ) as f:
                f.write(cam_data + "\n")

        except Exception as e:
            print(f"Failed to process stage '{stage_name}': {e}")

    print("Stage conversion complete.")


if __name__ == "__main__":
    convert_stages()
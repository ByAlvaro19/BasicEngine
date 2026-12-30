# Standard library imports for file paths, JSON parsing, and Sparrow XML handling
import os
import json
import glob
import re
import xml.etree.ElementTree as ET
from PIL import Image
import numpy as np

# Target output directories
OUTPUT_DIR = "extractednoteskins"
SPLASH_OUTPUT_DIR = "extractedsplashes"

# Input directories (new data/noteskins + legacy data/notestyles)
NOTESKINS_DIR = os.path.join("data", "noteskins")
NOTESTYLES_DIR = os.path.join("data", "notestyles")

# Search locations for image and XML asset resolution
ASSET_SEARCH_PATHS = [
    "images",
    "shared/images",
    "shared",
    "default/ui",
    "shared/ui",
    "."
]

# Note directional mapping for Scratch index output names
DIRECTION_MAP = {
    "left": "1",
    "down": "2",
    "up": "3",
    "right": "4"
}

# Psych Engine 0.7 style RGB channel colors per note direction:
#   - Red channel mask -> primary color
#   - Green channel mask -> white (#FFFFFF)
#   - Blue channel mask -> shadow / secondary color
DIRECTION_RGB_COLORS = {
    "1": {  # left / purple
        "r": (0xBE, 0x4F, 0x95),
        "g": (0xFF, 0xFF, 0xFF),
        "b": (0x3D, 0x1F, 0x59),
    },
    "2": {  # down / blue
        "r": (0x09, 0xFB, 0xFF),
        "g": (0xFF, 0xFF, 0xFF),
        "b": (0x1F, 0x4C, 0xBF),
    },
    "3": {  # up / green
        "r": (0x26, 0xF8, 0x17),
        "g": (0xFF, 0xFF, 0xFF),
        "b": (0x12, 0x43, 0x48),
    },
    "4": {  # right / red
        "r": (0xF8, 0x37, 0x3C),
        "g": (0xFF, 0xFF, 0xFF),
        "b": (0x65, 0x0E, 0x39),
    },
}


# Splashes are always colored with the right (red) note colors
SPLASH_COLOR_DIRECTION = "4"


def find_asset_files(asset_path_raw):
    """
    Locates actual PNG and XML assets based on asset string format.
    Handles 'UI/game/notes/NOTE_assets', 'shared:notes_corruption', etc.
    """
    if not asset_path_raw:
        return None, None

    clean_path = asset_path_raw.split(":")[-1].replace("\\", "/").lstrip("/")
    base_name = os.path.basename(clean_path).lower()
    rel_dir = os.path.dirname(clean_path)

    for root_dir in ASSET_SEARCH_PATHS:
        target_dir = os.path.join(root_dir, rel_dir) if rel_dir else root_dir
        if not os.path.exists(target_dir):
            continue

        try:
            actual_files = {f.lower(): f for f in os.listdir(target_dir)}
            png_key = f"{base_name}.png"
            xml_key = f"{base_name}.xml"

            if png_key in actual_files:
                png_path = os.path.join(target_dir, actual_files[png_key])
                xml_path = os.path.join(target_dir, actual_files[xml_key]) if xml_key in actual_files else None
                return png_path, xml_path
        except Exception:
            continue

    # Fallback recursive search
    png_path, xml_path = None, None
    for root, _, files in os.walk("."):
        for file in files:
            base, ext = os.path.splitext(file)
            if base.lower() == base_name:
                full_p = os.path.join(root, file)
                if ext.lower() == ".png" and not png_path:
                    png_path = full_p
                elif ext.lower() == ".xml" and not xml_path:
                    xml_path = full_p

    return png_path, xml_path


def parse_xml(xml_path):
    """Parses Sparrow XML atlas files securely."""
    if not xml_path or not os.path.exists(xml_path):
        return None
    try:
        tree = ET.parse(xml_path)
        return tree.getroot()
    except Exception as e:
        print(f"Error parsing XML '{xml_path}': {e}")
        return None


# A pixel counts as a "pure mask pixel" when exactly one RGB channel carries the signal
# (e.g. #FF0000, or a darker #800000) and the other two are ~0.
MASK_PURE_MIN = 40       # minimum strength of the active channel (0-255)
MASK_PURE_MAX_LEAK = 10  # max leftover in the other two channels (PNG/compression noise)
MASK_MIN_PIXELS = 20     # pixels needed per channel to count it as "present"


def detect_channel_mask(img):
    """
    Returns True if the image is an uncolored channel-mask sheet, i.e. it contains
    pure red (#FF0000-ish), pure green (#00FF00-ish) and/or pure blue (#0000FF-ish)
    pixels (darker/brighter shades included). At least two of the three channels must
    be present, so normal pre-colored sheets (legacy notestyles) are never touched.
    """
    rgba = np.asarray(img.convert("RGBA"), dtype=np.int16)
    visible = rgba[:, :, 3] > 0
    if not np.any(visible):
        return False

    r, g, b = rgba[:, :, 0], rgba[:, :, 1], rgba[:, :, 2]
    leak = MASK_PURE_MAX_LEAK
    pure_r = visible & (r >= MASK_PURE_MIN) & (g <= leak) & (b <= leak)
    pure_g = visible & (g >= MASK_PURE_MIN) & (r <= leak) & (b <= leak)
    pure_b = visible & (b >= MASK_PURE_MIN) & (r <= leak) & (g <= leak)

    present = sum(int(m.sum()) >= MASK_MIN_PIXELS for m in (pure_r, pure_g, pure_b))
    return present >= 2


def sheet_is_masked(sheet_img):
    """Cached detect_channel_mask() so a sheet is only analysed once."""
    cached = sheet_img.info.get("_channel_mask")
    if cached is None:
        cached = detect_channel_mask(sheet_img)
        sheet_img.info["_channel_mask"] = cached
        if cached:
            print("  Channel mask (#FF0000/#00FF00/#0000FF) detected -> recoloring")
    return cached


def apply_psych_rgb_shader(img, direction_num):
    """
    Psych Engine style RGB channel masking:
        out = clamp(R * red_color + G * green_color + B * blue_color)
    Every pixel is split into its red / green / blue amounts and each amount is
    multiplied by the color assigned to that channel, so:
      - a darker red (#800000) becomes a proportionally darker primary color
      - pixels closer to green become white, closer to blue become the shadow color
      - in-between pixels (anti-aliased edges, mixed glow) blend smoothly
      - white (R+G+B) stays white, black stays black
    The alpha channel is never touched (0 stays 0, semi-transparent stays as is).
    """
    colors = DIRECTION_RGB_COLORS.get(str(direction_num))
    if not colors:
        return img

    rgba = np.asarray(img.convert("RGBA"), dtype=np.float32)
    alpha = rgba[:, :, 3].copy()
    src = rgba[:, :, :3] / 255.0

    r_col = np.array(colors["r"], dtype=np.float32)
    g_col = np.array(colors["g"], dtype=np.float32)
    b_col = np.array(colors["b"], dtype=np.float32)

    out = (
        src[:, :, 0:1] * r_col
        + src[:, :, 1:2] * g_col
        + src[:, :, 2:3] * b_col
    )
    out = np.clip(out, 0.0, 255.0)

    result = np.empty_like(rgba)
    result[:, :, :3] = out
    result[:, :, 3] = alpha
    return Image.fromarray(np.rint(result).astype(np.uint8), mode="RGBA")


def crop_subtexture_with_frame(sub, sheet_img):
    """
    Crops a SubTexture from sheet_img, respects rotation, and reconstructs frame offset
    when frameWidth/frameHeight are specified so hold notes and hold ends aren't clipped.
    """
    x = int(float(sub.attrib.get("x", 0)))
    y = int(float(sub.attrib.get("y", 0)))
    w = int(float(sub.attrib.get("width", 0)))
    h = int(float(sub.attrib.get("height", 0)))

    if w <= 0 or h <= 0:
        return None

    crop = sheet_img.crop((x, y, x + w, y + h)).convert("RGBA")

    is_rotated = sub.attrib.get("rotated", "false").lower() == "true"
    if is_rotated:
        crop = crop.transpose(Image.Transpose.ROTATE_270)

    # Handle Sparrow frame offsets if present
    has_frame_dims = "frameWidth" in sub.attrib or "frameHeight" in sub.attrib
    if has_frame_dims:
        cur_w, cur_h = crop.size
        frame_w = int(float(sub.attrib.get("frameWidth", cur_w)))
        frame_h = int(float(sub.attrib.get("frameHeight", cur_h)))
        fx = int(float(sub.attrib.get("frameX", 0)))
        fy = int(float(sub.attrib.get("frameY", 0)))

        paste_x = max(0, -fx)
        paste_y = max(0, -fy)
        canvas_w = max(1, frame_w, paste_x + cur_w)
        canvas_h = max(1, frame_h, paste_y + cur_h)

        canvas = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
        canvas.paste(crop, (paste_x, paste_y))
        return canvas

    return crop


def apply_canvas_scaling(crop_img, scale_factor=5.6, is_pixel_art=False, stretch_hold_y=False):
    """
    Resizes and pads cropped sprites onto standardized canvas boundaries while preserving
    alpha transparency. Applies extra vertical stretch for hold bodies when requested.
    """
    rgba_crop = crop_img.convert("RGBA")
    w, h = rgba_crop.size
    if w <= 0 or h <= 0:
        return rgba_crop

    resample = Image.Resampling.NEAREST if is_pixel_art else Image.Resampling.LANCZOS

    scale_x = scale_factor
    scale_y = scale_factor * (3.0 if stretch_hold_y else 1.0)

    scaled_w = max(1, int(round(w * scale_x)))
    scaled_h = max(1, int(round(h * scale_y)))
    scaled_img = rgba_crop.resize((scaled_w, scaled_h), resample).convert("RGBA")

    canvas_w = scaled_w * 2
    canvas_h = scaled_h * 2
    canvas = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))

    paste_x = (canvas_w - scaled_w) // 2
    paste_y = (canvas_h - scaled_h) // 2
    canvas.paste(scaled_img, (paste_x, paste_y))

    return canvas


def process_and_save_subtexture(
    sub,
    sheet_img,
    scale,
    is_pixel,
    out_filename,
    direction_num=None,
    is_hold=False,
    is_holdend=False,
):
    """Crops, applies Psych 0.7 RGB channel coloring, scales, and saves a subtexture."""
    crop = crop_subtexture_with_frame(sub, sheet_img)
    if crop is None:
        return

    if direction_num and sheet_is_masked(sheet_img):
        crop = apply_psych_rgb_shader(crop, direction_num)

    # Hold pieces and hold ends use 4.0x base scale; hold bodies get extra vertical stretch
    effective_scale = 4.0 if (is_hold or is_holdend) else scale
    padded = apply_canvas_scaling(
        crop,
        scale_factor=effective_scale,
        is_pixel_art=is_pixel,
        stretch_hold_y=is_hold,
    )

    out_path = os.path.join(OUTPUT_DIR, out_filename)
    padded.save(out_path)
    print(f"Saved Note Asset: {out_filename}")


def build_data_map_from_noteskin_json(data):
    """
    Builds a normalized key -> {"prefix": xmlName} map from a noteskin JSON
    (such as receptorAnimations and noteAnimations in data/noteskins/*.json).
    """
    data_map = {}
    dir_names = ["left", "down", "up", "right"]

    # Receptor animations: list of 4 direction lists [left, down, up, right]
    receptor_anims = data.get("receptorAnimations", [])
    if isinstance(receptor_anims, list):
        for idx, anim_list in enumerate(receptor_anims[:4]):
            d_name = dir_names[idx]
            if not isinstance(anim_list, list):
                continue
            for item in anim_list:
                if not isinstance(item, dict):
                    continue
                xml_name = item.get("xmlName", "")
                anim_type = str(item.get("anim", "")).lower()
                if not xml_name:
                    continue
                if "static" in anim_type or "static" in xml_name.lower():
                    key = f"{d_name}Static"
                elif "press" in anim_type or "press" in xml_name.lower():
                    key = f"{d_name}Press"
                elif "confirm" in anim_type or "confirm" in xml_name.lower():
                    key = f"{d_name}Confirm"
                else:
                    key = f"{d_name}_{anim_type or xml_name}"
                data_map[key] = {"prefix": xml_name}

    # Note animations: list of 4 direction lists [left, down, up, right]
    note_anims = data.get("noteAnimations", [])
    if isinstance(note_anims, list):
        for idx, anim_list in enumerate(note_anims[:4]):
            d_name = dir_names[idx]
            if not isinstance(anim_list, list):
                continue
            for item in anim_list:
                if not isinstance(item, dict):
                    continue
                xml_name = item.get("xmlName", "")
                anim_type = str(item.get("anim", "")).lower()
                if not xml_name:
                    continue
                if "holdend" in anim_type or "end hold" in xml_name.lower():
                    key = f"{d_name}HoldEnd"
                elif "hold" in anim_type or "hold piece" in xml_name.lower():
                    key = f"{d_name}Hold"
                elif "scroll" in anim_type or xml_name.lower() == d_name:
                    key = f"{d_name}Note"
                else:
                    key = f"{d_name}_{anim_type or xml_name}"
                data_map[key] = {"prefix": xml_name}

    return data_map


def frame_number(sub):
    """Trailing frame number of a SubTexture name ('down confirm0002' -> 2)."""
    m = re.search(r"(\d+)$", sub.attrib.get("name", ""))
    return int(m.group(1)) if m else 0


def match_subtextures(subtextures, prefix):
    """
    SubTextures belonging to an animation prefix, sorted by frame number.
    Exact match first ('left' -> 'left0000', never 'left confirm0000'),
    then a plain startswith match for older atlases.
    """
    exact = re.compile(rf"^{re.escape(prefix)}\d*$")
    subs = [s for s in subtextures if exact.match(s.attrib.get("name", ""))]
    if not subs:
        subs = [s for s in subtextures if s.attrib.get("name", "").startswith(prefix)]
    return sorted(subs, key=frame_number)


def pick_frame(frames, index):
    """Frame whose number is `index` (e.g. 0002); falls back to the closest one available."""
    for f in frames:
        if frame_number(f) == index:
            return f
    return frames[min(index, len(frames) - 1)]


def find_hold_subtextures(subtextures):
    """Finds the single 'hold piece' and 'end hold' frames of an atlas (frame 0 of each)."""
    piece, end = [], []
    for sub in subtextures:
        n = re.sub(r"\d+$", "", sub.attrib.get("name", "")).lower().replace(" ", "").replace("_", "")
        if n.startswith(("endhold", "holdend")):
            end.append(sub)
        elif n.startswith(("holdpiece", "piecehold")):
            piece.append(sub)
    piece.sort(key=frame_number)
    end.sort(key=frame_number)
    return (piece[0] if piece else None), (end[0] if end else None)


def extract_strumline_and_notes(notestyle_name, assets_data):
    """
    Extracts note, hold piece, hold end and strumline graphics per direction (1-4):
    - Static  (frame 0000)            -> _0   (never colored)
    - Note                            -> plain name
    - Press   (frame 0000 / 0002)     -> _4 / _5
    - Confirm (frame 0000/0001/0002)  -> _3 / _2 / _1
    - Hold piece / Hold end           -> _hold / _holdend (the atlas has ONE of each,
      it is duplicated for directions 1-4 and colored per direction)

    Returns True if hold pieces were exported from the XML atlas.
    """
    processed_outputs = set()
    holds_from_xml = False

    for asset_key in ["note", "noteStrumline"]:
        if asset_key not in assets_data:
            continue

        asset_info = assets_data[asset_key]
        asset_path = asset_info.get("assetPath", "")
        png_path, xml_path = find_asset_files(asset_path)

        if not png_path:
            continue

        scale = float(asset_info.get("scale", 0.7)) * 5.6
        is_pixel = asset_info.get("isPixel", False) or (os.path.getsize(png_path) < 15360)

        data_map = asset_info.get("data", {})
        root = parse_xml(xml_path)

        try:
            sheet_img = Image.open(png_path).convert("RGBA")
        except Exception as e:
            print(f"Error reading image '{png_path}': {e}")
            continue

        if root is None or len(root) == 0:
            continue

        subtextures = root.findall("SubTexture")
        suffix = f"_{notestyle_name}" if notestyle_name != "default" else ""

        # Hold pieces from the atlas itself (handled below, not through the JSON keys)
        hold_sub, holdend_sub = find_hold_subtextures(subtextures)

        for key, val in data_map.items():
            prefix = val.get("prefix", "")
            if not prefix:
                continue

            key_l = key.lower()
            direction_num = None
            for dir_name, dir_id in DIRECTION_MAP.items():
                if dir_name in key_l:
                    direction_num = dir_id
                    break

            if not direction_num:
                continue

            is_hold_key = "hold" in key_l
            if is_hold_key and (hold_sub is not None or holdend_sub is not None):
                continue  # handled by the XML hold step below

            frames = match_subtextures(subtextures, prefix)
            if not frames:
                continue

            if "static" in key_l:
                out_filename = f"{direction_num}_0{suffix}.png"
                if out_filename not in processed_outputs:
                    # Static receptors are never channel-colored
                    process_and_save_subtexture(
                        frames[0], sheet_img, scale, is_pixel, out_filename,
                        direction_num=None
                    )
                    processed_outputs.add(out_filename)

            elif "press" in key_l:
                for frame_idx, sfx in ((0, "_4"), (2, "_5")):
                    out_filename = f"{direction_num}{sfx}{suffix}.png"
                    if out_filename not in processed_outputs:
                        process_and_save_subtexture(
                            pick_frame(frames, frame_idx), sheet_img, scale, is_pixel,
                            out_filename, direction_num=direction_num
                        )
                        processed_outputs.add(out_filename)

            elif "confirm" in key_l:
                for frame_idx, sfx in ((0, "_3"), (1, "_2"), (2, "_1")):
                    out_filename = f"{direction_num}{sfx}{suffix}.png"
                    if out_filename not in processed_outputs:
                        process_and_save_subtexture(
                            pick_frame(frames, frame_idx), sheet_img, scale, is_pixel,
                            out_filename, direction_num=direction_num
                        )
                        processed_outputs.add(out_filename)

            elif "holdend" in key_l:
                out_filename = f"{direction_num}_holdend{suffix}.png"
                if out_filename not in processed_outputs:
                    process_and_save_subtexture(
                        frames[0], sheet_img, 4.0, is_pixel, out_filename,
                        direction_num=direction_num, is_holdend=True
                    )
                    processed_outputs.add(out_filename)

            elif "hold" in key_l:
                out_filename = f"{direction_num}_hold{suffix}.png"
                if out_filename not in processed_outputs:
                    process_and_save_subtexture(
                        frames[0], sheet_img, 4.0, is_pixel, out_filename,
                        direction_num=direction_num, is_hold=True
                    )
                    processed_outputs.add(out_filename)

            else:
                out_filename = f"{direction_num}{suffix}.png"
                if out_filename not in processed_outputs:
                    process_and_save_subtexture(
                        frames[0], sheet_img, scale, is_pixel, out_filename,
                        direction_num=direction_num
                    )
                    processed_outputs.add(out_filename)

        # Hold piece / hold end: one sprite each in the atlas, duplicated for 1-4
        # and colored per direction (left, down, up, right)
        for dir_num in ["1", "2", "3", "4"]:
            hold_out = f"{dir_num}_hold{suffix}.png"
            if hold_sub is not None and hold_out not in processed_outputs:
                process_and_save_subtexture(
                    hold_sub, sheet_img, 4.0, is_pixel, hold_out,
                    direction_num=dir_num, is_hold=True
                )
                processed_outputs.add(hold_out)
                holds_from_xml = True

            holdend_out = f"{dir_num}_holdend{suffix}.png"
            if holdend_sub is not None and holdend_out not in processed_outputs:
                process_and_save_subtexture(
                    holdend_sub, sheet_img, 4.0, is_pixel, holdend_out,
                    direction_num=dir_num, is_holdend=True
                )
                processed_outputs.add(holdend_out)
                holds_from_xml = True

    return holds_from_xml


def extract_hold_notes(notestyle_name, assets_data):
    """
    Splits non-XML 8-strip hold note sprite sheets and applies 4.0x scaling directly.
    """
    hold_png = None
    if "holdNote" in assets_data:
        asset_path = assets_data["holdNote"].get("assetPath", "")
        hold_png, _ = find_asset_files(asset_path)

    if not hold_png or not os.path.exists(hold_png):
        for search_root in ASSET_SEARCH_PATHS:
            if not os.path.exists(search_root):
                continue
            for root, _, files in os.walk(search_root):
                for file in files:
                    if file.lower().endswith(".png") and "_hold" in file.lower():
                        if (
                            notestyle_name.lower() in file.lower()
                            or notestyle_name.lower() in root.lower()
                            or notestyle_name == "default"
                        ):
                            hold_png = os.path.join(root, file)
                            break
                if hold_png:
                    break
            if hold_png:
                break

    if not hold_png or not os.path.exists(hold_png):
        return

    try:
        sheet = Image.open(hold_png).convert("RGBA")
    except Exception as e:
        print(f"Error opening hold image sheet '{hold_png}': {e}")
        return

    w, h = sheet.size
    slice_w = w / 8.0
    suffix = f"_{notestyle_name}" if notestyle_name != "default" else ""
    is_pixel = os.path.getsize(hold_png) < 15360
    use_mask = sheet_is_masked(sheet)

    slice_mapping = [
        (0, "1", f"1_hold{suffix}.png", True, False),
        (1, "1", f"1_holdend{suffix}.png", False, True),
        (2, "2", f"2_hold{suffix}.png", True, False),
        (3, "2", f"2_holdend{suffix}.png", False, True),
        (4, "3", f"3_hold{suffix}.png", True, False),
        (5, "3", f"3_holdend{suffix}.png", False, True),
        (6, "4", f"4_hold{suffix}.png", True, False),
        (7, "4", f"4_holdend{suffix}.png", False, True),
    ]

    for idx, dir_num, out_filename, is_hold, is_holdend in slice_mapping:
        x1 = int(round(idx * slice_w))
        x2 = int(round((idx + 1) * slice_w))
        y1 = 0
        y2 = h - 5 if is_holdend else h

        if y2 > y1 and x2 > x1:
            cropped = sheet.crop((x1, y1, x2, y2)).convert("RGBA")
            if use_mask:
                cropped = apply_psych_rgb_shader(cropped, dir_num)
            padded = apply_canvas_scaling(
                cropped,
                scale_factor=4.0,
                is_pixel_art=is_pixel,
                stretch_hold_y=is_hold,
            )

            out_path = os.path.join(OUTPUT_DIR, out_filename)
            padded.save(out_path)
            print(f"Saved 4.0x Hold Note: {out_filename} -> {OUTPUT_DIR}")


def extract_splashes(notestyle_name, assets_data):
    """
    Extracts up to 4 unique frames of the splash spritesheet,
    naming them splash1_*noteskinname*.png, splash2_*noteskinname*.png, etc.
    """
    if "noteSplash" not in assets_data:
        return

    splash_info = assets_data["noteSplash"]
    asset_path = splash_info.get("assetPath", "")
    png_path, xml_path = find_asset_files(asset_path)

    if not png_path or not xml_path:
        return

    root = parse_xml(xml_path)
    if root is None or len(root) == 0:
        return

    try:
        sheet_img = Image.open(png_path).convert("RGBA")
    except Exception as e:
        print(f"Error opening splash sheet '{png_path}': {e}")
        return

    suffix = f"_{notestyle_name}" if notestyle_name != "default" else ""
    is_pixel = splash_info.get("isPixel", False) or (os.path.getsize(png_path) < 15360)

    use_mask = sheet_is_masked(sheet_img)
    unique_crops = []
    for sub in root.findall("SubTexture"):
        x = int(float(sub.attrib.get("x", 0)))
        y = int(float(sub.attrib.get("y", 0)))
        w = int(float(sub.attrib.get("width", 0)))
        h = int(float(sub.attrib.get("height", 0)))

        crop_box = (x, y, x + w, y + h)
        if crop_box not in unique_crops:
            unique_crops.append(crop_box)

        if len(unique_crops) >= 4:
            break

    for idx, (x1, y1, x2, y2) in enumerate(unique_crops, start=1):
        crop = sheet_img.crop((x1, y1, x2, y2)).convert("RGBA")
        # Every splash frame is colored as the right (red) note, direction "4"
        if use_mask:
            crop = apply_psych_rgb_shader(crop, SPLASH_COLOR_DIRECTION)
        padded = apply_canvas_scaling(crop, scale_factor=1.8, is_pixel_art=is_pixel)

        out_filename = f"splash{idx}{suffix}.png"
        out_path = os.path.join(SPLASH_OUTPUT_DIR, out_filename)
        padded.save(out_path)
        print(f"Saved Splash Asset: {out_filename}")


def normalize_notestyle_assets(data):
    """
    Normalizes either a new noteskin JSON (with 'noteTexture', 'splashTexture', 'receptorAnimations',
    'noteAnimations', 'isPixel') or a legacy notestyle JSON (with 'assets').
    """
    if isinstance(data.get("assets"), dict) and data["assets"]:
        return data["assets"]

    normalized = {}
    is_pixel = bool(data.get("isPixel", False))
    note_tex = data.get("noteTexture") or data.get("assetPath") or ""
    splash_tex = data.get("splashTexture") or ""
    built_map = build_data_map_from_noteskin_json(data)

    if note_tex:
        normalized["note"] = {
            "assetPath": note_tex,
            "scale": 0.7,
            "isPixel": is_pixel,
            "data": built_map,
        }

    if splash_tex:
        normalized["noteSplash"] = {
            "assetPath": splash_tex,
            "isPixel": is_pixel,
        }

    return normalized


def process_notestyles():
    """Main function parsing noteskins in data/noteskins and legacy notestyles in data/notestyles."""
    source_dirs = [d for d in [NOTESKINS_DIR, NOTESTYLES_DIR] if os.path.exists(d)]
    if not source_dirs:
        print(f"Neither '{NOTESKINS_DIR}' nor '{NOTESTYLES_DIR}' exists.")
        return

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    os.makedirs(SPLASH_OUTPUT_DIR, exist_ok=True)

    json_files = []
    for s_dir in source_dirs:
        json_files.extend(sorted(glob.glob(os.path.join(s_dir, "*.json"))))

    if not json_files:
        print("No notestyle/noteskin JSON files found.")
        return

    for json_path in json_files:
        notestyle_name = os.path.splitext(os.path.basename(json_path))[0]

        try:
            with open(json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            print(f"Failed to read notestyle/noteskin JSON '{json_path}': {e}")
            continue

        print(f"\nProcessing Noteskin/Notestyle: {notestyle_name}")
        assets = normalize_notestyle_assets(data)

        holds_from_xml = extract_strumline_and_notes(notestyle_name, assets)
        if not holds_from_xml:
            # Old compatibility: only used when the atlas XML has no hold sprites
            extract_hold_notes(notestyle_name, assets)
        extract_splashes(notestyle_name, assets)

    print("\nNoteskin/notestyle conversion completed successfully.")


if __name__ == "__main__":
    process_notestyles()
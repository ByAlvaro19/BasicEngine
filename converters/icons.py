# Import required modules for file path operations, JSON handling, XML parsing, and image processing
import os
import json
import glob
import re
import xml.etree.ElementTree as ET
from PIL import Image

# Directory constants for reading character data and saving extracted icons
CHARACTERS_DIR = os.path.join("data", "characters")  # Legacy directory containing character JSON metadata
GAMEPLAY_CHARACTERS_DIR = os.path.join("gameplay", "characters")  # Newer character folder layout: gameplay/characters/<char>/<json & icon>
OUTPUT_ICONS_DIR = "extractedicons"                 # Output directory where converted PNG icons will be saved


def _folder_has_animation_json(folder):
    """Returns True if `folder` contains Animation.json (case-insensitive)."""
    # Guard against missing or non-directory paths before listing entries
    if not folder or not os.path.isdir(folder):
        return False
    try:
        # Check every entry case-insensitively so Atlas folders are detected on any OS
        return any(
            entry.lower() == "animation.json" and os.path.isfile(os.path.join(folder, entry))
            for entry in os.listdir(folder)
        )
    except Exception:
        return False


def _is_atlas_support_json(json_file):
    """Returns True for AnimateAtlas internal JSONs like Animation.json or spritemap*.json."""
    base_lower = os.path.basename(json_file).lower()
    # Skip core AnimateAtlas descriptor and spritemap sheet JSONs
    if base_lower == "animation.json" or re.fullmatch(r"spritemap\d*\.json", base_lower):
        return True
    parent_dir = os.path.dirname(json_file)
    # Skip extra helper JSONs inside an Atlas folder that don't match the folder's character name
    if _folder_has_animation_json(parent_dir) and base_lower != f"{os.path.basename(parent_dir).lower()}.json":
        return True
    return False


def find_icon_file(health_icon, search_context_dirs=None):
    """
    Locates the matching icon image file based on health_icon name across new and legacy directory structures.
    Checks gameplay/characters subfolders (when provided), images/ui/icons, images/UI/game/HUD/icons first,
    then falls back to legacy icon/image folders.
    Handles 'shared:icons/icon-bf' or raw 'icon-bf' formats.
    """
    # Return None if no health icon identifier was passed
    if not health_icon:
        return None

    # Strip library prefixes if present (e.g., 'shared:icons/icon-bf' -> 'icon-bf')
    clean_icon = health_icon.split(":")[-1].replace("\\", "/")
    base_icon = os.path.basename(clean_icon)

    # Strip redundant 'icon-' prefix if present to normalize search terms
    if base_icon.lower().startswith("icon-"):
        base_icon = base_icon[5:]

    # Define candidate filenames to search for in case-sensitive environments
    candidate_names = [
        f"icon-{base_icon}.png",
        f"Icon-{base_icon}.png",
        f"ICON-{base_icon}.png",
        f"{base_icon}.png"
    ]

    # Priority search paths: character folder/subfolders (for newer layout), ui/HUD icons folders, then legacy folders
    search_dirs = []
    if search_context_dirs:
        for ctx_dir in search_context_dirs:
            if ctx_dir and os.path.isdir(ctx_dir):
                # Include the character's folder and any nested subfolders inside it
                for root, _, _ in os.walk(ctx_dir):
                    if root not in search_dirs:
                        search_dirs.append(root)

    # Keep all existing default icon directories and prepend images/ui/icons (plus shared variant) for new support
    for default_dir in [
        os.path.join("images", "ui", "icons"),
        os.path.join("shared", "images", "ui", "icons"),
        os.path.join("shared", "images", "UI", "game", "HUD", "icons"),
        os.path.join("images", "UI", "game", "HUD", "icons"),
        os.path.join("shared", "images", "icons"),
        os.path.join("images", "icons"),
        os.path.join("shared", "images"),
        "images",
        "icons",
        "shared",
        "."
    ]:
        # Deduplicate while preserving lookup priority order
        if default_dir not in search_dirs:
            search_dirs.append(default_dir)

    # First pass: Check direct paths with exact file name matches
    for s_dir in search_dirs:
        for fname in candidate_names:
            full_path = os.path.join(s_dir, fname)
            if os.path.exists(full_path):
                return full_path

    # Second pass: Check directories using case-insensitive search if direct match fails
    target_lower = f"icon-{base_icon.lower()}.png"
    plain_lower = f"{base_icon.lower()}.png"
    for s_dir in search_dirs:
        if not os.path.exists(s_dir):
            continue
        try:
            for f in os.listdir(s_dir):
                f_lower = f.lower()
                if f_lower == target_lower or f_lower == plain_lower:
                    return os.path.join(s_dir, f)
        except Exception:
            continue

    return None


def scale_icon(crop_img, scale_factor):
    """
    Scales the cropped icon image using nearest-neighbor interpolation to maintain clean pixel art edges.
    Accepts scale_factor dynamically (e.g., 2x or 3x).
    """
    w, h = crop_img.size  # Get current dimensions of the cropped slice
    return crop_img.resize((w * scale_factor, h * scale_factor), Image.Resampling.NEAREST)  # Rescale without blurring


def crop_frame_from_xml(xml_path, img, frame_name):
    """
    Parses a Sparrow v2 XML spritesheet to extract and place a named SubTexture frame onto its canvas.
    """
    try:
        # Parse XML root structure
        tree = ET.parse(xml_path)
        root = tree.getroot()

        # Iterate over XML elements to match requested frame name
        for sub in root.findall("SubTexture"):
            if sub.attrib.get("name") == frame_name:
                # Extract coordinates and size from XML attributes
                x = int(float(sub.attrib.get("x", 0)))
                y = int(float(sub.attrib.get("y", 0)))
                w = int(float(sub.attrib.get("width", 0)))
                h = int(float(sub.attrib.get("height", 0)))

                # Extract frame offset parameters if defined
                frame_x = int(float(sub.attrib.get("frameX", 0)))
                frame_y = int(float(sub.attrib.get("frameY", 0)))
                frame_w = int(float(sub.attrib.get("frameWidth", w)))
                frame_h = int(float(sub.attrib.get("frameHeight", h)))

                # Slice region from main source image
                cropped = img.crop((x, y, x + w, y + h))

                # Create transparent canvas based on frame size specs
                frame_canvas = Image.new("RGBA", (frame_w, frame_h), (0, 0, 0, 0))

                # Compute paste offset coordinates
                paste_x = abs(frame_x) if frame_x < 0 else 0
                paste_y = abs(frame_y) if frame_y < 0 else 0

                # Paste cropped sub-texture onto reconstructed canvas
                frame_canvas.paste(cropped, (paste_x, paste_y))
                return frame_canvas
    except Exception as e:
        print(f"Error parsing XML '{xml_path}' for frame '{frame_name}': {e}")

    return None


def parse_vslice_health_icon(data_json, char_name):
    """
    Extracts icon name from character JSON format.
    Supports both direct string and dictionary object 'healthIcon': {'id': '...'} formats.
    """
    # Extract healthIcon attribute safely regardless of key casing (e.g. mewmew.json uses "healthicon")
    health_icon_raw = data_json.get("healthIcon") or data_json.get("healthicon")

    # If healthIcon is a nested dictionary, retrieve its 'id' field
    if isinstance(health_icon_raw, dict):
        return health_icon_raw.get("id", char_name)
    # If healthIcon is a string name, return directly
    elif isinstance(health_icon_raw, str):
        return health_icon_raw

    # Fallback to character name if no icon key was present
    return char_name


def _collect_character_json_entries():
    """Collects (json_path, context_dirs) from legacy data/characters and gameplay/characters subfolders."""
    entries = []

    # Legacy data/characters JSONs
    if os.path.exists(CHARACTERS_DIR):
        for json_file in sorted(glob.glob(os.path.join(CHARACTERS_DIR, "**", "*.json"), recursive=True)):
            if os.path.isfile(json_file) and not _is_atlas_support_json(json_file):
                entries.append((json_file, [os.path.dirname(json_file)]))

    # Newer gameplay/characters/<char_folder>/.../*.json layout
    if os.path.isdir(GAMEPLAY_CHARACTERS_DIR):
        for char_folder in sorted(os.listdir(GAMEPLAY_CHARACTERS_DIR)):
            char_folder_path = os.path.join(GAMEPLAY_CHARACTERS_DIR, char_folder)
            if not os.path.isdir(char_folder_path):
                continue

            for json_file in sorted(glob.glob(os.path.join(char_folder_path, "**", "*.json"), recursive=True)):
                if os.path.isfile(json_file) and not _is_atlas_support_json(json_file):
                    # Search both the JSON's immediate folder and the character's root folder (including subfolders)
                    ctx_dirs = [os.path.dirname(json_file), char_folder_path]
                    entries.append((json_file, ctx_dirs))

    return entries


def process_character_icons():
    """
    Main function to process character health icons.
    Splits 2-frame icon sheets (Left: _1, Right: _0) and 3-frame icon sheets (Left: _1, Mid: _0, Right: _2),
    with scaling applied (3x if total image width < 100px, 2x otherwise).
    """
    has_legacy_dir = os.path.exists(CHARACTERS_DIR)
    has_gameplay_dir = os.path.exists(GAMEPLAY_CHARACTERS_DIR)

    # Check if at least one character directory exists before continuing
    if not has_legacy_dir and not has_gameplay_dir:
        print(f"Directory '{CHARACTERS_DIR}' does not exist.")
        return

    # Ensure output directory exists
    os.makedirs(OUTPUT_ICONS_DIR, exist_ok=True)

    # Search for character JSON metadata files across legacy and gameplay/characters folders
    json_entries = _collect_character_json_entries()
    if not json_entries:
        print(f"No JSON files found in '{CHARACTERS_DIR}'.")
        return

    # Loop through each character JSON configuration file
    for json_path, context_dirs in json_entries:
        # Extract character name from file path
        char_name = os.path.splitext(os.path.basename(json_path))[0]

        # Load JSON data
        try:
            with open(json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            print(f"Failed to read JSON for '{char_name}': {e}")
            continue

        # Find corresponding icon path on disk (checking character subfolder, ui/icons, HUD icons, and legacy paths)
        health_icon = parse_vslice_health_icon(data, char_name)
        icon_path = find_icon_file(health_icon, search_context_dirs=context_dirs)

        if not icon_path:
            print(f"[Warning] Could not find icon for character '{char_name}' (healthIcon: '{health_icon}')")
            continue

        print(f"Processing icon for '{char_name}': {icon_path}")

        try:
            # Open source image file
            with Image.open(icon_path) as img:
                width, height = img.size  # Read dimensions of full icon sheet

                # Determine scale factor based on image width threshold (<100px width -> 3x scale, else 2x)
                scale_factor = 3 if width < 100 else 2

                # Check if a matching XML spritesheet file exists
                xml_path = os.path.splitext(icon_path)[0] + ".xml"
                if not os.path.exists(xml_path):
                    alt_xml = os.path.splitext(icon_path)[0] + ".XML"
                    if os.path.exists(alt_xml):
                        xml_path = alt_xml

                # Handle XML-based icon sheets
                if os.path.exists(xml_path):
                    # Process idle0000 frame -> saves as _0.png
                    idle_frame = crop_frame_from_xml(xml_path, img, "idle0000")
                    if idle_frame:
                        scaled_idle = scale_icon(idle_frame, scale_factor)
                        scaled_idle.save(os.path.join(OUTPUT_ICONS_DIR, f"{char_name}_0.png"))
                    else:
                        print(f"[Warning] Frame 'idle0000' not found in XML '{xml_path}'.")

                    # Process losing0000 frame -> saves as _1.png
                    losing_frame = crop_frame_from_xml(xml_path, img, "losing0000")
                    if losing_frame:
                        scaled_losing = scale_icon(losing_frame, scale_factor)
                        scaled_losing.save(os.path.join(OUTPUT_ICONS_DIR, f"{char_name}_1.png"))
                    else:
                        print(f"[Warning] Frame 'losing0000' not found in XML '{xml_path}'.")

                    # Process winning0000 frame if present -> saves as _2.png
                    winning_frame = crop_frame_from_xml(xml_path, img, "winning0000")
                    if winning_frame:
                        scaled_winning = scale_icon(winning_frame, scale_factor)
                        scaled_winning.save(os.path.join(OUTPUT_ICONS_DIR, f"{char_name}_2.png"))

                # Handle image grid icon sheets (non-XML)
                else:
                    # Check for 3-icon layout (width >= 450 or aspect ratio ~3:1)
                    if width >= 450 or abs((width / height) - 3.0) < 0.5:
                        one_third_width = width // 3  # Calculate width of individual icon slice

                        # Left slice -> saves as _1.png
                        left_crop = scale_icon(img.crop((0, 0, one_third_width, height)), scale_factor)
                        left_crop.save(os.path.join(OUTPUT_ICONS_DIR, f"{char_name}_1.png"))

                        # Middle slice -> saves as _0.png
                        mid_crop = scale_icon(img.crop((one_third_width, 0, one_third_width * 2, height)), scale_factor)
                        mid_crop.save(os.path.join(OUTPUT_ICONS_DIR, f"{char_name}_0.png"))

                        # Right slice -> saves as _2.png
                        right_crop = scale_icon(img.crop((one_third_width * 2, 0, width, height)), scale_factor)
                        right_crop.save(os.path.join(OUTPUT_ICONS_DIR, f"{char_name}_2.png"))

                    # Standard 2-icon layout (Left: _1, Right: _0)
                    else:
                        half_width = width // 2  # Calculate mid-point of 2-frame icon sheet

                        # Left slice (Losing/Alt icon) -> saves as _1.png
                        left_crop = scale_icon(img.crop((0, 0, half_width, height)), scale_factor)
                        left_crop.save(os.path.join(OUTPUT_ICONS_DIR, f"{char_name}_1.png"))

                        # Right slice (Normal icon) -> saves as _0.png
                        right_crop = scale_icon(img.crop((half_width, 0, width, height)), scale_factor)
                        right_crop.save(os.path.join(OUTPUT_ICONS_DIR, f"{char_name}_0.png"))

        except Exception as e:
            print(f"Failed to split icon image for '{char_name}': {e}")

    print("\nIcon extraction completed successfully.")


# Entry point execution
if __name__ == "__main__":
    process_character_icons()
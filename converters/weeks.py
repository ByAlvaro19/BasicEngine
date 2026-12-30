# Import required standard library modules and Pillow for image processing
import os
import json
import glob
import re
from PIL import Image

# Input directories: new ui/story-mode/levels and data/weeks first, plus legacy data/levels for backward compatibility
STORY_LEVELS_DIR = os.path.join("ui", "story-mode", "levels")
WEEKS_DIR = os.path.join("data", "weeks")
LEVELS_DIR = os.path.join("data", "levels")

# Output directories for week metadata TXT files and scaled title card graphics
OUTPUT_DIR = "extractedweeksdata"
IMAGE_OUTPUT_DIR = "extractedweeks"

# Search paths for week title / story menu images
IMAGE_DIRS = [
    STORY_LEVELS_DIR,
    "shared/images/storymenu/titles",
    "images/storymenu/titles",
    "shared/images/storymenu",
    "images/storymenu",
    "shared/images",
    "images",
    "shared",
    "."
]


def parse_lenient_json(file_path):
    """
    Parses week/level JSON files safely while handling trailing commas
    or comments if present.
    """
    with open(file_path, "r", encoding="utf-8") as f:
        content = f.read()

    # Clean standard JSON trailing commas
    try:
        clean_content = re.sub(r',\s*([\}\]])', r'\1', content)
        return json.loads(clean_content)
    except Exception:
        pass

    # Fallback to json5 parser if installed
    try:
        import json5
        return json5.loads(content)
    except Exception:
        pass

    # Fallback regex fixes for missing comma delimiters
    fixed = re.sub(r'([\]"}\d])\s*\n\s*([\["{])', r'\1,\n\2', content)
    fixed = re.sub(r'("[^"]+")\s+([\[{])', r'\1, \2', fixed)
    fixed = re.sub(r',\s*([\}\]])', r'\1', fixed)

    return json.loads(fixed)


def scale_image(img_path, dest_path, scale=2.0):
    """
    Scales target story menu title card image by 2x for output.
    """
    try:
        with Image.open(img_path) as img:
            w, h = img.size
            new_w = max(1, int(w * scale))
            new_h = max(1, int(h * scale))
            resized = img.resize((new_w, new_h), Image.Resampling.NEAREST)
            resized.save(dest_path)
            print(f"  Scaled image 2x: {os.path.basename(img_path)} -> {dest_path}")
    except Exception as e:
        print(f"  Failed to scale image '{img_path}': {e}")


def find_title_asset_image(title_asset, level_key, context_dirs=None):
    """
    Locates the corresponding title graphic for a week/level asset path or week key.
    Handles library prefixes ('shared:storymenu/titles/remnants') and relative subfolders.
    """
    candidates = []

    if title_asset:
        clean_asset = title_asset.split(":")[-1].replace("\\", "/")
        base_asset = os.path.basename(clean_asset)
        sub_dir = os.path.dirname(clean_asset)

        # 1. Exact path relative to root/search folders
        candidates.append((sub_dir, base_asset))
        # 2. Path prepended with 'shared/' if not already included
        if sub_dir and not sub_dir.startswith("shared"):
            candidates.append((f"shared/{sub_dir}", base_asset))
        # 3. Direct filename match
        candidates.append(("", base_asset))

    # Fallback using week/level key and common 'week<key>' naming
    candidates.append(("", level_key))
    candidates.append(("", level_key.lower()))
    if not level_key.lower().startswith("week"):
        candidates.append(("", f"week{level_key.lower()}"))
        candidates.append(("", f"week_{level_key.lower()}"))

    search_roots = []
    if context_dirs:
        for c_dir in context_dirs:
            if c_dir and os.path.isdir(c_dir):
                for root, _, _ in os.walk(c_dir):
                    if root not in search_roots:
                        search_roots.append(root)

    for img_dir in IMAGE_DIRS:
        if img_dir not in search_roots:
            search_roots.append(img_dir)

    for sub_path, name in candidates:
        if not name:
            continue
        for root in search_roots:
            target_dir = os.path.join(root, sub_path) if sub_path else root
            if not os.path.exists(target_dir):
                continue

            for ext in [".png", ".jpg", ".jpeg"]:
                target_file = os.path.join(target_dir, f"{name}{ext}")
                if os.path.exists(target_file):
                    return target_file

    # Fallback inside level subfolders: if a single PNG image sits right alongside the level JSON, return it
    if context_dirs:
        for c_dir in context_dirs:
            if c_dir and os.path.isdir(c_dir):
                for root, _, files in os.walk(c_dir):
                    pngs = sorted(f for f in files if f.lower().endswith((".png", ".jpg", ".jpeg")))
                    if len(pngs) == 1:
                        return os.path.join(root, pngs[0])

    return None


def extract_song_ids(data):
    """
    Extracts normalized song IDs from 'songs' entries supporting:
      - ["SORETRO", [0, 0, 0]] (week JSON array format)
      - "song-name" (string format)
      - {"id": "song-name", ...} (level JSON dict format)
    """
    songs = data.get("songs", [])
    parsed_songs = []

    if not isinstance(songs, list):
        return parsed_songs

    for song in songs:
        raw_id = ""
        if isinstance(song, str):
            raw_id = song
        elif isinstance(song, (list, tuple)) and len(song) > 0 and isinstance(song[0], str):
            raw_id = song[0]
        elif isinstance(song, dict):
            raw_id = str(song.get("id", "") or song.get("song", "") or "")

        song_id = raw_id.lower().strip().replace(" ", "-")
        if song_id:
            parsed_songs.append(song_id)

    return parsed_songs


def is_story_mode_hidden(data):
    """
    Determines whether story mode should be hidden from either:
      - 'hideStoryMode': true (week JSON boolean)
      - 'visible': false (level JSON boolean)
    """
    if "hideStoryMode" in data:
        return bool(data.get("hideStoryMode"))
    if "visible" in data:
        return not bool(data.get("visible"))
    return False


def _collect_story_level_entries():
    """Collects (base_name, json_path, source_label, context_dirs) from ui/story-mode/levels."""
    entries = []
    if not os.path.isdir(STORY_LEVELS_DIR):
        return entries

    # Direct JSON files in ui/story-mode/levels
    for path in sorted(glob.glob(os.path.join(STORY_LEVELS_DIR, "*.json"))):
        base = os.path.splitext(os.path.basename(path))[0]
        entries.append((base, path, STORY_LEVELS_DIR, [os.path.dirname(path)]))

    # Level subfolders in ui/story-mode/levels/<level_folder>/<json + png>
    for sub_entry in sorted(os.listdir(STORY_LEVELS_DIR)):
        sub_path = os.path.join(STORY_LEVELS_DIR, sub_entry)
        if not os.path.isdir(sub_path):
            continue
        for json_file in sorted(glob.glob(os.path.join(sub_path, "**", "*.json"), recursive=True)):
            if os.path.isfile(json_file):
                base = os.path.splitext(os.path.basename(json_file))[0]
                ctx = [os.path.dirname(json_file), sub_path]
                entries.append((base, json_file, STORY_LEVELS_DIR, ctx))

    return entries


def collect_week_entries():
    """
    Collects JSON files from ui/story-mode/levels, data/weeks (primary), and data/levels (legacy fallback).
    If the same base filename exists across sources, newer paths (ui/story-mode/levels -> data/weeks) take priority.
    """
    entries_by_name = {}

    if os.path.exists(LEVELS_DIR):
        for path in sorted(glob.glob(os.path.join(LEVELS_DIR, "*.json"))):
            base = os.path.splitext(os.path.basename(path))[0]
            entries_by_name[base.lower()] = (base, path, "data/levels", [os.path.dirname(path)])

    if os.path.exists(WEEKS_DIR):
        for path in sorted(glob.glob(os.path.join(WEEKS_DIR, "*.json"))):
            base = os.path.splitext(os.path.basename(path))[0]
            entries_by_name[base.lower()] = (base, path, "data/weeks", [os.path.dirname(path)])

    for base, path, src_label, ctx in _collect_story_level_entries():
        entries_by_name[base.lower()] = (base, path, src_label, ctx)

    return [entries_by_name[k] for k in sorted(entries_by_name.keys())]


def convert_weeks_and_levels():
    """
    Reads week/level configuration files from ui/story-mode/levels, data/weeks, and data/levels
    and exports data TXT files, master song order, and scaled story menu graphics.
    """
    has_story_levels = os.path.exists(STORY_LEVELS_DIR)
    has_weeks = os.path.exists(WEEKS_DIR)
    has_levels = os.path.exists(LEVELS_DIR)

    if not has_story_levels and not has_weeks and not has_levels:
        print(f"Neither '{STORY_LEVELS_DIR}', '{WEEKS_DIR}', nor '{LEVELS_DIR}' exists.")
        return

    entries = collect_week_entries()
    if not entries:
        print(f"No week/level JSON files found in '{STORY_LEVELS_DIR}', '{WEEKS_DIR}', or '{LEVELS_DIR}'.")
        return

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    os.makedirs(IMAGE_OUTPUT_DIR, exist_ok=True)

    all_week_songs = []

    for filename_base, json_path, source_label, context_dirs in entries:
        try:
            data = parse_lenient_json(json_path)
        except Exception as e:
            print(f"Failed to read JSON '{json_path}': {e}")
            continue

        print(f"Processing week/level ({source_label}): {filename_base}")

        output_lines = [f"{{{filename_base.lower()}}}"]
        week_songs = extract_song_ids(data)
        output_lines.extend(week_songs)

        if is_story_mode_hidden(data):
            output_lines.append("{hidestorymode}")

        out_txt_path = os.path.join(OUTPUT_DIR, f"{filename_base}.txt")
        with open(out_txt_path, "w", encoding="utf-8") as f:
            f.write("\n".join(output_lines) + "\n")

        all_week_songs.extend(week_songs)

        # Locate and export title asset image
        title_asset = data.get("titleAsset", "")
        img_path = find_title_asset_image(title_asset, filename_base, context_dirs=context_dirs)

        if img_path:
            _, ext = os.path.splitext(img_path)
            out_img_path = os.path.join(IMAGE_OUTPUT_DIR, f"week_{filename_base}{ext}")
            scale_image(img_path, out_img_path, scale=2.0)
        else:
            print(f"  Warning: Couldn't find a title card image for '{filename_base}'.")

    # Generate complete song order listing
    song_order_path = os.path.join(OUTPUT_DIR, "songorder.txt")
    with open(song_order_path, "w", encoding="utf-8") as f:
        f.write("\n".join(all_week_songs) + "\n")

    print(f"\nSaved master song order to: {song_order_path}")
    print("Week/level conversion completed successfully.")


if __name__ == "__main__":
    convert_weeks_and_levels()
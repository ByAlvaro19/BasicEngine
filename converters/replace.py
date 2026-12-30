# Imports for path resolution, file operations, XML parsing, image handling, and audio conversion
import os
import shutil
import glob
import xml.etree.ElementTree as ET
from PIL import Image
from pydub import AudioSegment


def find_vslice_audio_file(base_folders, folder_keyword, target_base_name):
    """
    Finds audio files inside folders matching a specific keyword (e.g., 'breakfast', 'freakymenu').
    Filters out character/style suffixes like '-pico' or '-pixel', prioritizing the base variant.
    Supports checking multiple base directories (e.g. shared vs root).
    """
    for base_folder in base_folders:
        if not os.path.exists(base_folder):
            continue

        # Search for directories containing the keyword
        for root, dirs, _ in os.walk(base_folder):
            for dir_name in dirs:
                if folder_keyword.lower() in dir_name.lower():
                    target_dir = os.path.join(root, dir_name)
                    # Find all .ogg files inside the matched directory
                    ogg_files = glob.glob(os.path.join(target_dir, "*.ogg"))

                    # Filter out variant suffixes like -pico, -pixel, -remnants, etc.
                    base_matches = [
                        f for f in ogg_files
                        if not any(suffix in os.path.basename(f).lower() for suffix in ["-pico", "-pixel", "-remnants"])
                    ]

                    if base_matches:
                        return base_matches[0]
                    elif ogg_files:
                        # Fallback to the first available audio file if no exact base match exists
                        return sorted(ogg_files)[0]
    return None


def find_sound_by_keyword(script_dir, keyword, fallback_candidates):
    """
    Searches sounds and shared/sounds folders for any audio file containing the keyword (case-insensitive).
    If found, returns its full path. Otherwise, falls back to the list of candidate paths.
    """
    search_dirs = [
        os.path.join(script_dir, "shared", "sounds"),
        os.path.join(script_dir, "sounds")
    ]

    # Search for files containing keyword across sound directories
    for s_dir in search_dirs:
        if not os.path.exists(s_dir):
            continue

        for root, _, files in os.walk(s_dir):
            for file in files:
                if file.lower().endswith((".ogg", ".wav", ".mp3")):
                    if keyword.lower() in file.lower():
                        return os.path.join(root, file)

    # Fall back to checking exact candidate relative paths
    return find_first_existing_file(script_dir, fallback_candidates)


def find_gameover_audio(gameover_dirs, is_end_track=False):
    """
    Locates game over audio files in target directories (e.g. 'shared/music/gameplay/gameover').
    Selects the base variant (e.g., gameOver.ogg) while ignoring variant suffixes like '-pico' or '-pixel'.
    """
    for gameover_dir in gameover_dirs:
        if not os.path.exists(gameover_dir):
            continue

        all_oggs = glob.glob(os.path.join(gameover_dir, "*.ogg"))

        # Determine match criteria based on whether we are looking for the end/retry loop or the main loop
        candidate_files = []
        for f in all_oggs:
            file_name = os.path.basename(f)

            if is_end_track:
                if file_name.lower().startswith("gameoverend"):
                    candidate_files.append(f)
            else:
                if file_name.lower().startswith("gameover") and not file_name.lower().startswith("gameoverend"):
                    candidate_files.append(f)

        if not candidate_files:
            continue

        # Filter out variant suffixes (like -pico, -pixel) to pick the clean base track
        clean_base = [f for f in candidate_files if "-" not in os.path.basename(f)]
        if clean_base:
            return clean_base[0]

        return sorted(candidate_files)[0]

    return None


def find_first_existing_file(script_dir, candidates):
    """
    Utility function that iterates through candidate relative file paths and returns
    the first path that physically exists on disk.
    """
    for rel_path in candidates:
        if not rel_path:
            continue
        if os.path.exists(rel_path):
            return rel_path
        possible_path = os.path.join(script_dir, rel_path)
        if os.path.exists(possible_path):
            return possible_path
    return None


def normalize_ui_asset_base_name(raw_base_name):
    """
    Normalizes UI asset names:
    - 'ready2'/'set2'/'go2' -> 'ready'/'set'/'go'
    - 'epic' -> 'marvelous'
    """
    lower_name = raw_base_name.lower()
    if lower_name in ["ready2", "set2", "go2"]:
        return lower_name.replace("2", "")
    if lower_name == "epic":
        return "marvelous"
    return raw_base_name


def is_judgment_or_number_sprite(base_name):
    """Returns True for rating and combo number sprites that get 2.5x scaling."""
    lower_name = base_name.lower()
    if lower_name in ["sick", "good", "bad", "shit", "shoot", "epic", "marvelous"]:
        return True
    if lower_name.startswith("num") and lower_name[3:].isdigit():
        return True
    return False


def export_ui_image(
    src_path,
    output_base_dir,
    out_base_name,
    ext,
    target_locations,
    force_output_name=None,
):
    """
    Exports a UI image (with 2.5x scaling for ratings/numbers, or direct copy for other UI sprites)
    and writes its corresponding location metadata .txt file.
    """
    norm_base = normalize_ui_asset_base_name(out_base_name)

    if force_output_name:
        out_filename = force_output_name
        txt_base = os.path.splitext(force_output_name)[0]
    else:
        if norm_base.lower() == "shit":
            txt_base = "shoot"
            out_filename = f"shoot{ext.lower()}"
        else:
            txt_base = norm_base
            out_filename = f"{norm_base}{ext.lower()}"

    dest_asset_path = os.path.join(output_base_dir, out_filename)
    txt_filename = f"{txt_base}.txt"
    dest_txt_path = os.path.join(output_base_dir, txt_filename)

    if is_judgment_or_number_sprite(norm_base) or is_judgment_or_number_sprite(txt_base):
        with Image.open(src_path) as img:
            new_w = max(1, int(img.width * 2.5))
            new_h = max(1, int(img.height * 2.5))
            scaled_img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
            scaled_img.save(dest_asset_path, optimize=True, compress_level=9)
        print(f"Scaled (2.5x Optimized) & Saved: {src_path} -> {out_filename}")
    else:
        shutil.copy2(src_path, dest_asset_path)
        print(f"Copied unscaled original image: {src_path} -> {out_filename}")

    with open(dest_txt_path, "w", encoding="utf-8") as f:
        f.write("\n".join(target_locations))
    print(f"Created location TXT: {txt_filename}")


def process_hud_and_skins(script_dir, output_base_dir):
    """
    Processes default UI judgments/numbers/countdown from:
      - images/UI/game/HUD/combo (num0-num9)
      - images/UI/game/HUD/ratings (sick, good, bad, shit, epic -> marvelous)
      - images/UI/game/HUD/countdown (ready, set, go, etc.)
    And processes UI skin subfolders under images/UI/game/<skin>/{combo,ratings,countdown}
    exporting with '_<skin>' suffix (e.g. num4_pixel.png, sick_pixel.png).
    """
    ui_game_roots = [
        os.path.join(script_dir, "shared", "images", "UI", "game"),
        os.path.join(script_dir, "images", "UI", "game"),
    ]

    # 1) Default HUD folder: images/UI/game/HUD/{combo,ratings,countdown}
    hud_subfolders = {
        "combo": ["UI//Judgments"],
        "ratings": ["UI//Judgments"],
        "countdown": ["UI//Countdown"],
    }

    for game_root in ui_game_roots:
        hud_dir = os.path.join(game_root, "HUD")
        if not os.path.isdir(hud_dir):
            continue

        for sub_name, target_locs in hud_subfolders.items():
            sub_dir = os.path.join(hud_dir, sub_name)
            if not os.path.isdir(sub_dir):
                continue

            for file_name in sorted(os.listdir(sub_dir)):
                if not file_name.lower().endswith((".png", ".jpg", ".jpeg")):
                    continue
                src_file = os.path.join(sub_dir, file_name)
                base_n, ext_n = os.path.splitext(file_name)
                export_ui_image(
                    src_path=src_file,
                    output_base_dir=output_base_dir,
                    out_base_name=base_n,
                    ext=ext_n,
                    target_locations=target_locs,
                )

    # 2) UI skin folders in images/UI/game/<skin>/{combo,ratings,countdown}
    seen_skins = set()
    for game_root in ui_game_roots:
        if not os.path.isdir(game_root):
            continue

        for entry in sorted(os.listdir(game_root)):
            skin_dir = os.path.join(game_root, entry)
            if not os.path.isdir(skin_dir):
                continue
            if entry.lower() == "hud":
                continue

            skin_name = entry
            for sub_name, target_locs in hud_subfolders.items():
                sub_dir = os.path.join(skin_dir, sub_name)
                if not os.path.isdir(sub_dir):
                    continue

                for file_name in sorted(os.listdir(sub_dir)):
                    if not file_name.lower().endswith((".png", ".jpg", ".jpeg")):
                        continue

                    src_file = os.path.join(sub_dir, file_name)
                    base_n, ext_n = os.path.splitext(file_name)
                    norm_base = normalize_ui_asset_base_name(base_n)

                    # Preserve 'shoot' naming for 'shit' on skin exports as well
                    if norm_base.lower() == "shit":
                        suffixed_base = f"shoot_{skin_name}"
                    else:
                        suffixed_base = f"{norm_base}_{skin_name}"

                    dedup_key = (skin_name.lower(), sub_name.lower(), suffixed_base.lower())
                    if dedup_key in seen_skins:
                        continue
                    seen_skins.add(dedup_key)

                    export_ui_image(
                        src_path=src_file,
                        output_base_dir=output_base_dir,
                        out_base_name=suffixed_base,
                        ext=ext_n,
                        target_locations=target_locs,
                        force_output_name=f"{suffixed_base}{ext_n.lower()}",
                    )


def process_replace_assets():
    """Main function to scan, convert, scale, and save V-Slice replace assets."""
    script_dir = os.path.dirname(os.path.abspath(__file__))
    output_base_dir = os.path.join(script_dir, "extractedreplace")
    os.makedirs(output_base_dir, exist_ok=True)

    # Dynamic Audio Resolvers for V-Slice paths (checks shared/ then local root)
    breakfast_path = find_vslice_audio_file(
        [os.path.join(script_dir, "shared", "music"), os.path.join(script_dir, "music")],
        "breakfast",
        "breakfast"
    )
    freaky_path = find_vslice_audio_file(
        [os.path.join(script_dir, "shared", "music"), os.path.join(script_dir, "music")],
        "freakymenu",
        "freakyMenu"
    )

    gameover_dirs = [
        os.path.join(script_dir, "shared", "music", "gameplay", "gameover"),
        os.path.join(script_dir, "music", "gameplay", "gameover")
    ]
    gameover_loop_path = find_gameover_audio(gameover_dirs, is_end_track=False)
    gameover_end_path = find_gameover_audio(gameover_dirs, is_end_track=True)

    # Sound Keyword Resolvers (with fallbacks to exact filenames)
    confirm_path = find_sound_by_keyword(
        script_dir, "select", ["shared/sounds/confirmMenu.ogg", "sounds/confirmMenu.ogg"]
    )
    scroll_path = find_sound_by_keyword(
        script_dir, "scroll", ["shared/sounds/scrollMenu.ogg", "sounds/scrollMenu.ogg"]
    )
    cancel_path = find_sound_by_keyword(
        script_dir, "back", ["shared/sounds/cancelMenu.ogg", "sounds/cancelMenu.ogg"]
    )

    # Asset target mapping configuration checking shared/ path variants first (legacy + fallback compatibility)
    asset_mappings = {
        "sounds/scrollMenu.ogg": ([scroll_path], ["Menu//Menu", "Menu//Text"]),
        "sounds/confirmMenu.ogg": ([confirm_path], ["Menu//Menu", "Menu//Text", "Menu//IntroMenu"]),
        "sounds/cancelMenu.ogg": ([cancel_path], ["Menu//Menu", "Menu//Text"]),

        "breakfast.mp3": ([breakfast_path], ["Menu//Text"]),
        "freakyMenu.mp3": ([freaky_path], ["Menu//IntroMenu"]),
        "gameOver.mp3": ([gameover_loop_path], ["Game//Death"]),
        "gameOverEnd.mp3": ([gameover_end_path], ["Game//Death"]),

        "sounds/intro3.ogg": (["shared/sounds/intro3.ogg", "sounds/intro3.ogg", "shared/sounds/default/intro3.ogg", "sounds/default/intro3.ogg"], ["UI//Countdown"]),
        "sounds/intro2.ogg": (["shared/sounds/intro2.ogg", "sounds/intro2.ogg", "shared/sounds/default/intro2.ogg", "sounds/default/intro2.ogg"], ["UI//Countdown"]),
        "sounds/intro1.ogg": (["shared/sounds/intro1.ogg", "sounds/intro1.ogg", "shared/sounds/default/intro1.ogg", "sounds/default/intro1.ogg"], ["UI//Countdown"]),
        "sounds/introGo.ogg": (["shared/sounds/introGo.ogg", "sounds/introGo.ogg", "shared/sounds/default/introGo.ogg", "sounds/default/introGo.ogg"], ["UI//Countdown"]),

        "images/ready.png": (
            [
                "shared/images/UI/game/HUD/countdown/ready.png",
                "images/UI/game/HUD/countdown/ready.png",
                "shared/images/ready2.png",
                "images/ready2.png",
                "shared/images/ready.png",
                "images/ready.png",
            ],
            ["UI//Countdown"],
        ),
        "images/set.png": (
            [
                "shared/images/UI/game/HUD/countdown/set.png",
                "images/UI/game/HUD/countdown/set.png",
                "shared/images/set2.png",
                "images/set2.png",
                "shared/images/set.png",
                "images/set.png",
            ],
            ["UI//Countdown"],
        ),
        "images/go.png": (
            [
                "shared/images/UI/game/HUD/countdown/go.png",
                "images/UI/game/HUD/countdown/go.png",
                "shared/images/go2.png",
                "images/go2.png",
                "shared/images/go.png",
                "images/go.png",
            ],
            ["UI//Countdown"],
        ),

        "images/healthbar.png": (["shared/images/UI/game/healthbar.png", "images/UI/game/healthbar.png", "shared/images/healthbar.png", "images/healthbar.png"], ["UI//Health/icons"]),
        "images/menuBG.png": (["shared/images/menuBG.png", "images/menuBG.png"], ["Menu//Menu"]),
        "images/sick.png": (
            ["shared/images/UI/game/HUD/ratings/sick.png", "images/UI/game/HUD/ratings/sick.png", "shared/images/sick.png", "images/sick.png"],
            ["UI//Judgments"],
        ),
        "images/good.png": (
            ["shared/images/UI/game/HUD/ratings/good.png", "images/UI/game/HUD/ratings/good.png", "shared/images/good.png", "images/good.png"],
            ["UI//Judgments"],
        ),
        "images/bad.png": (
            ["shared/images/UI/game/HUD/ratings/bad.png", "images/UI/game/HUD/ratings/bad.png", "shared/images/bad.png", "images/bad.png"],
            ["UI//Judgments"],
        ),
        "images/shit.png": (
            ["shared/images/UI/game/HUD/ratings/shit.png", "images/UI/game/HUD/ratings/shit.png", "shared/images/shit.png", "images/shit.png"],
            ["UI//Judgments"],
        ),
        "images/epic.png": (
            ["shared/images/UI/game/HUD/ratings/epic.png", "images/UI/game/HUD/ratings/epic.png", "shared/images/epic.png", "images/epic.png"],
            ["UI//Judgments"],
        ),
    }

    # Include judgment numbers 0-9 with new HUD/combo paths first and legacy paths as fallback
    for i in range(10):
        asset_mappings[f"images/num{i}.png"] = (
            [
                f"shared/images/UI/game/HUD/combo/num{i}.png",
                f"images/UI/game/HUD/combo/num{i}.png",
                f"shared/images/num{i}.png",
                f"images/num{i}.png",
            ],
            ["UI//Judgments"],
        )

    # Iterative file extraction and processing loop
    for target_name, (candidate_paths, target_locations) in asset_mappings.items():
        src_path = find_first_existing_file(script_dir, candidate_paths)

        if not src_path:
            print(f"Skipping missing asset: {target_name}")
            continue

        # Format output file names and target text metadata
        if target_name.endswith(".mp3"):
            out_filename = target_name
            base_name = os.path.splitext(target_name)[0]
            txt_filename = f"{base_name}.txt"
            ext = ".ogg"
        else:
            # Force target default name if mapping key specifies a sounds/ path
            if target_name.startswith("sounds/"):
                out_filename = os.path.basename(target_name)
                base_name = os.path.splitext(out_filename)[0]
                ext = os.path.splitext(src_path)[1]
            else:
                filename = os.path.basename(src_path)
                base_name, ext = os.path.splitext(filename)

            base_name = normalize_ui_asset_base_name(base_name)

            if base_name.lower() == "shit":
                out_filename = "shoot.png"
                txt_filename = "shoot.txt"
            else:
                out_filename = f"{base_name}.mp3" if ext.lower() in [".ogg", ".wav"] else f"{base_name}{ext}"
                txt_filename = f"{base_name}.txt"

        dest_asset_path = os.path.join(output_base_dir, out_filename)

        # Convert OGG/WAV audio files to 64k MP3 format
        if ext.lower() in [".ogg", ".wav", ".mp3"] or target_name.endswith(".mp3"):
            try:
                if ext.lower() == ".wav":
                    audio = AudioSegment.from_wav(src_path)
                elif ext.lower() == ".mp3":
                    audio = AudioSegment.from_mp3(src_path)
                else:
                    audio = AudioSegment.from_ogg(src_path)

                audio.export(dest_asset_path, format="mp3", bitrate="64k")
                print(f"Converted & Compressed: {src_path} -> {out_filename}")
            except Exception as e:
                print(f"Failed to convert {src_path}: {e}")
                continue
        else:
            # Apply 2.5x scaling to judgment UI sprites and combo numbers
            if is_judgment_or_number_sprite(base_name):
                with Image.open(src_path) as img:
                    new_w = max(1, int(img.width * 2.5))
                    new_h = max(1, int(img.height * 2.5))
                    scaled_img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
                    scaled_img.save(dest_asset_path, optimize=True, compress_level=9)
                print(f"Scaled (2.5x Optimized) & Saved: {src_path} -> {out_filename}")
            else:
                shutil.copy2(src_path, dest_asset_path)
                print(f"Copied unscaled original image: {src_path} -> {out_filename}")

        # Write placement target metadata text file
        dest_txt_path = os.path.join(output_base_dir, txt_filename)
        with open(dest_txt_path, "w", encoding="utf-8") as f:
            f.write("\n".join(target_locations))
        print(f"Created location TXT: {txt_filename}")

    # Process new HUD subfolders and UI skin folders under images/UI/game/
    process_hud_and_skins(script_dir, output_base_dir)

    # Process first frame extraction for logoBumpin spritesheet (checking shared/ directory first)
    logo_png_path = find_first_existing_file(script_dir, ["shared/images/logoBumpin.png", "images/logoBumpin.png"])
    logo_xml_path = find_first_existing_file(script_dir, ["shared/images/logoBumpin.xml", "images/logoBumpin.xml"])

    if logo_png_path and logo_xml_path:
        try:
            tree = ET.parse(logo_xml_path)
            root = tree.getroot()
            first_subtexture = root.find("SubTexture")

            if first_subtexture is not None:
                x = int(float(first_subtexture.attrib.get("x", 0)))
                y = int(float(first_subtexture.attrib.get("y", 0)))
                w = int(float(first_subtexture.attrib.get("width", 0)))
                h = int(float(first_subtexture.attrib.get("height", 0)))

                if w > 0 and h > 0:
                    with Image.open(logo_png_path) as img:
                        first_frame = img.crop((x, y, x + w, y + h))
                        dest_logo_path = os.path.join(output_base_dir, "logoBumpin.png")
                        first_frame.save(dest_logo_path, optimize=True, compress_level=9)

                    dest_logo_txt = os.path.join(output_base_dir, "logoBumpin.txt")
                    with open(dest_logo_txt, "w", encoding="utf-8") as f:
                        f.write("Menu//IntroMenu")

                    print("Extracted original first frame of logoBumpin.png -> Menu//IntroMenu")
        except Exception as e:
            print(f"Failed to process logoBumpin.png frame: {e}")

    print("\nV-Slice asset replacement processing completed.")


if __name__ == "__main__":
    process_replace_assets()
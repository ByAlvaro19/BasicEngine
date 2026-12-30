# Script to extract song audio into MP3s under extractedsongs/<song_id>/.
# Supports:
#   1) gameplay/songs/<songname>/ (new layout: each song in its own folder, with audio in folder, audio/, or subfolders)
#   2) songs/<songname>/audio/ (subfolder structure with vocal/inst tracks)
#   3) songs/<songname>/ (legacy flat song folder structure)
# Groups audio files by variation suffix (e.g., "", "-erect", "-pico"), merges vocal tracks
# per variation (including case-sensitive Voices-player.ogg and Voices-opponent.ogg),
# and exports MP3s under extractedsongs/<song_id>/.

import os
import re
from pydub import AudioSegment


def collect_audio_files(folder_path):
    """Returns supported audio filenames in folder_path, or [] if folder does not exist."""
    # Return empty list if the target path is not a valid directory
    if not os.path.isdir(folder_path):
        return []
    # Keep only supported audio extensions in this directory
    return [
        f
        for f in sorted(os.listdir(folder_path))
        if os.path.isfile(os.path.join(folder_path, f))
        and f.lower().endswith((".ogg", ".wav", ".mp3", ".flac"))
    ]


def _resolve_song_audio_dir(song_path):
    """Finds the directory containing audio files for a song folder (checking audio/, root, then subfolders)."""
    # Check standard "audio" subfolder first
    audio_subdir = os.path.join(song_path, "audio")
    if os.path.isdir(audio_subdir) and collect_audio_files(audio_subdir):
        return audio_subdir

    # Check the song folder itself (where tracks live directly in newer layouts)
    if collect_audio_files(song_path):
        return song_path

    # Walk nested subfolders inside the song folder if audio files are placed deeper
    for root, _, _ in os.walk(song_path):
        if root != song_path and collect_audio_files(root):
            return root

    return song_path


def _discover_song_folders(base_dir):
    """Collects (song_folder_name, song_folder_path) across gameplay/songs and legacy songs/."""
    discovered = []
    seen_paths = set()

    # Search newer gameplay/songs/<songname> layout first, then legacy songs/<songname>
    candidate_roots = [
        os.path.join(base_dir, "gameplay", "songs"),
        os.path.join(base_dir, "songs"),
    ]

    for root_dir in candidate_roots:
        if not os.path.isdir(root_dir):
            continue
        for entry in sorted(os.listdir(root_dir)):
            full_path = os.path.join(root_dir, entry)
            # Deduplicate by resolved path in case of symlinks or overlapping roots
            real_path = os.path.realpath(full_path)
            if os.path.isdir(full_path) and real_path not in seen_paths:
                seen_paths.add(real_path)
                discovered.append((entry, full_path))

    return discovered


def _overlay_tracks(track_paths):
    """Loads audio tracks and overlays them onto a shared timeline starting at 0ms."""
    merged_audio = None
    for track_path in track_paths:
        audio_track = AudioSegment.from_file(track_path)
        if merged_audio is None:
            merged_audio = audio_track
        else:
            # Extend base length if a later track is longer so audio is not truncated
            if len(audio_track) > len(merged_audio):
                merged_audio = merged_audio + AudioSegment.silent(
                    duration=len(audio_track) - len(merged_audio)
                )
            merged_audio = merged_audio.overlay(audio_track, position=0)
    return merged_audio


def _is_voice_track(filename):
    """Returns True for case-sensitive Voices-player.ogg / Voices-opponent.ogg or general voice tracks."""
    stem, ext = os.path.splitext(filename)
    # Explicitly support exact case-sensitive Voices-player.ogg and Voices-opponent.ogg
    if ext == ".ogg" and stem.startswith(("Voices-player", "Voices-opponent")):
        return True
    # Also match other voice tracks (like Voices-opp, Voices-pico, etc.)
    return "voice" in filename.lower()


def process_songs():
    """Locates audio files in input directories, groups them by variation suffix, merges vocal tracks, and converts outputs to MP3."""
    # Define script root and output paths
    base_dir = os.path.dirname(os.path.abspath(__file__))
    legacy_input_dir = os.path.join(base_dir, "songs")
    gameplay_input_dir = os.path.join(base_dir, "gameplay", "songs")
    output_dir = os.path.join(base_dir, "extractedsongs")

    # Ensure at least one source song directory exists before running
    if not os.path.exists(legacy_input_dir) and not os.path.exists(gameplay_input_dir):
        print(f"Directory '{legacy_input_dir}' does not exist.")
        return

    os.makedirs(output_dir, exist_ok=True)

    # Gather list of valid song subdirectories across gameplay/songs and songs
    song_entries = _discover_song_folders(base_dir)
    total_songs = len(song_entries)

    if total_songs == 0:
        print("No song folders found.")
        return

    # Set compression bitrate target
    bitrate = "64k"

    print(
        f"\nStarting song processing... Found {total_songs} song folder(s).\n"
    )

    # Loop through each individual song folder
    for song_idx, (song_folder, song_path) in enumerate(song_entries, start=1):
        song_folder_lower = song_folder.lower()
        source_audio_dir = _resolve_song_audio_dir(song_path)
        audio_files = collect_audio_files(source_audio_dir)

        if not audio_files:
            continue

        # Group audio files by their variation suffix (e.g., "" for base, "-erect" for erect variation)
        variations = {}

        # Match Inst files (e.g., "Inst-erect" -> "-erect")
        inst_pattern = re.compile(r"^inst((?:-.+)?)$", re.IGNORECASE)
        # Match case-sensitive Voices-player / Voices-opponent (and optional -suffix), plus legacy voices-opp
        case_voices_pattern = re.compile(r"^Voices-(?:opponent|player)((?:-.+)?)$")
        legacy_voices_pattern = re.compile(
            r"^voices-(?:opponent|player|opp)((?:-.+)?)$", re.IGNORECASE
        )

        # First pass: detect variation suffixes from Inst and Voices tracks
        for f in audio_files:
            name_no_ext = os.path.splitext(f)[0]

            inst_match = inst_pattern.match(name_no_ext)
            if inst_match:
                sfx = inst_match.group(1).lower()
                if sfx not in variations:
                    variations[sfx] = []

            case_voices_match = case_voices_pattern.match(name_no_ext)
            if case_voices_match:
                sfx = case_voices_match.group(1).lower()
                if sfx not in variations:
                    variations[sfx] = []
                continue

            voices_match = legacy_voices_pattern.match(name_no_ext)
            if voices_match:
                sfx = voices_match.group(1).lower()
                if sfx not in variations:
                    variations[sfx] = []

        # Ensure base variation "" exists
        if "" not in variations:
            variations[""] = []

        # Second pass: assign every audio file to its matching variation suffix group
        for f in audio_files:
            name_no_ext = os.path.splitext(f)[0].lower()
            assigned = False

            # Check longest suffixes first so "-erect" matches before shorter/empty suffixes
            for sfx in sorted(variations.keys(), key=len, reverse=True):
                if sfx and name_no_ext.endswith(sfx):
                    variations[sfx].append(f)
                    assigned = True
                    break

            # Default to base variation when no suffix matches
            if not assigned:
                variations[""].append(f)

        # Process each detected variation as an individual song folder
        for sfx, group_files in variations.items():
            if not group_files:
                continue

            # Build distinct output song ID (e.g., "madness" or "madness-erect")
            output_song_id = f"{song_folder_lower}{sfx}"
            target_folder = os.path.join(output_dir, output_song_id)
            os.makedirs(target_folder, exist_ok=True)

            print(
                f"[{song_idx}/{total_songs}] Processing variation '{output_song_id}' ({len(group_files)} audio file(s)) from '{os.path.relpath(source_audio_dir, base_dir)}'"
            )

            # Collect all vocal files for this variation (Voices-player, Voices-opponent, Voices-opp, etc.)
            voice_files = [f for f in group_files if _is_voice_track(f)]

            # Merge multiple vocal tracks (such as Voices-player.ogg + Voices-opponent.ogg) into one MP3
            if len(voice_files) > 1:
                out_name = f"Voices_{output_song_id}.mp3"
                out_file_path = os.path.join(target_folder, out_name)

                if os.path.exists(out_file_path):
                    print(
                        f"  Skipping merged '{out_name}' (already exists)"
                    )
                else:
                    print(
                        f"  Merging voice files for {output_song_id}: {', '.join(voice_files)}..."
                    )
                    voice_paths = [os.path.join(source_audio_dir, vf) for vf in voice_files]
                    merged_audio = _overlay_tracks(voice_paths)

                    print(
                        f"  Exporting merged '{out_name}' at {bitrate}..."
                    )
                    merged_audio.export(
                        out_file_path, format="mp3", bitrate=bitrate
                    )
                    print(f"  Finished merged '{out_name}'")

            # Process standalone tracks (such as Inst or a single voice file)
            for file_idx, file in enumerate(group_files, start=1):
                # Skip vocal files already merged into Voices_<output_song_id>.mp3
                if len(voice_files) > 1 and file in voice_files:
                    print(
                        f"  (File {file_idx}/{len(group_files)}) Skipping '{file}' (merged into Voices)"
                    )
                    continue

                name_without_ext = os.path.splitext(file)[0]

                # Normalize output filename prefix
                if "inst" in name_without_ext.lower():
                    base_name = f"Inst_{output_song_id}"
                elif _is_voice_track(file):
                    base_name = f"Voices_{output_song_id}"
                else:
                    base_name = f"{name_without_ext.capitalize()}_{output_song_id}"

                out_name = f"{base_name}.mp3"
                out_file_path = os.path.join(target_folder, out_name)
                file_path = os.path.join(source_audio_dir, file)

                if os.path.exists(out_file_path):
                    print(
                        f"  (File {file_idx}/{len(group_files)}) Skipping '{out_name}' (already exists)"
                    )
                    continue

                print(
                    f"  (File {file_idx}/{len(group_files)}) Reading '{file}'..."
                )
                audio = AudioSegment.from_file(file_path)
                print(
                    f"  (File {file_idx}/{len(group_files)}) Exporting '{out_name}' at {bitrate}..."
                )
                audio.export(out_file_path, format="mp3", bitrate=bitrate)

                print(
                    f"  (File {file_idx}/{len(group_files)}) Finished '{out_name}'"
                )

        print(
            f"[{song_idx}/{total_songs}] Finished processing folder: '{song_folder}'\n"
        )

    print(f"All {total_songs} song(s) processed successfully!")


if __name__ == "__main__":
    process_songs()
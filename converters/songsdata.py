# Updated script to support:
#   1) gameplay/songs/<songname>/ (new layout: each song in its own folder with JSONs, skipping manifest.json, plus charts/ or data/)
#   2) data/songs/<songname>/ (V-Slice multi-difficulty single JSON format, plus charts/ or data/)
#   3) songs/<songname>/charts/ or songs/<songname>/data/ (split difficulty JSONs like hard.json, normal.json, easy.json + events.json)
# Extracts single highest-priority chart difficulty (night -> erect -> hard -> normal -> easy).
# Maps event values, adds Focus Camera events on mustHitSection changes, orders events by time,
# and outputs converted text files per song and suffix variation (e.g., -pico, -erect).
# Formatting note data as {time}: {noteID}: {customnote}: {holdlenght}.

import json
import os
import re


def parse_lenient_json(file_path):
    """Attempts standard json, then json5, then simple regex-based syntax fixes."""
    # Note: Read raw string content from target json file
    with open(file_path, "r", encoding="utf-8") as f:
        content = f.read()

    # Note: Try standard json parser first
    try:
        return json.loads(content)
    except Exception:
        pass

    # Note: Try json5 if installed
    try:
        import json5

        return json5.loads(content)
    except Exception:
        pass

    # Note: Clean up common JSON formatting issues (missing or trailing commas)
    fixed = re.sub(r'(["\d\]}])\s*\n\s*(["{])', r"\1,\n\2", content)
    fixed = re.sub(r",\s*([}\]])", r"\1", fixed)

    return json.loads(fixed)


def format_comma_values(values):
    """Joins non-empty string values with '/' so ease/type/beatduration are slash-separated."""
    # Note: Filter out None or blank entries before joining with '/'
    cleaned = [str(v).strip() for v in values if v is not None and str(v).strip() != ""]
    return "/".join(cleaned)


def clamp_beat_duration(dur_val, default="4", max_beats=15.0):
    """
    Normalizes beat duration:
    - Defaults to "4" if empty/missing/unparseable
    - Caps numeric values at max_beats (15), formatting clean integers without .0
    """
    # Note: Return default string when duration is missing or blank
    raw = str(dur_val).strip() if dur_val is not None else ""
    if not raw:
        return str(default)

    try:
        num = float(raw)
    except (ValueError, TypeError):
        return str(default)

    # Note: Clamp beat duration to max_beats (15)
    if num > max_beats:
        num = max_beats

    # Note: Format whole numbers cleanly (e.g. 15.0 -> "15", 4.0 -> "4") while keeping decimals
    if num.is_integer():
        return str(int(num))
    return str(num)


def split_ease_name_and_type(ease_str):
    """
    Splits an ease string like 'cubeInOut' or 'quadOut' into (ease_base, ease_type)
    e.g. 'cubeInOut' -> ('cube', 'inout'), 'linear' -> ('linear', '').
    """
    # Note: Clean whitespace and lowercase for consistent ease formatting
    s = str(ease_str or "").strip()
    if not s:
        return "", ""
    m = re.match(r"^([a-zA-Z]+?)(InOut|In|Out)?$", s, re.IGNORECASE)
    if m:
        base = m.group(1).lower()
        etype = (m.group(2) or "").lower()
        return base, etype
    return s.lower(), ""


def format_tween_second_value(raw_v1, raw_v2, event_dict=None):
    """
    Formats the second event value for tween events as "ease/type/beatduration"
    (e.g. "linear/inout/4"), defaulting beatduration to "4" and capping at 15.
    """
    # Note: If coming from a V-Slice event dictionary, pull ease/easeDir/duration directly
    if isinstance(event_dict, dict):
        ease_raw = event_dict.get("ease", "")
        type_raw = event_dict.get("easeDir", event_dict.get("type", ""))
        dur_raw = event_dict.get("duration", event_dict.get("beatDuration", event_dict.get("beats", "")))
        base, etype = split_ease_name_and_type(ease_raw)
        if not etype and type_raw:
            etype = str(type_raw).strip().lower()
        final_dur = clamp_beat_duration(dur_raw, default="4", max_beats=15.0)
        return format_comma_values([base, etype, final_dur])

    # Note: For Psych/list events, extract duration from v1 (e.g. "1.2, .3") or v2,
    # and extract ease/type from v2 (e.g. "quintIn" or ".3, cubeInOut") or v1.
    v1_parts = [p.strip() for p in re.split(r"[,;/]+", str(raw_v1 or "")) if p.strip() != ""]
    v2_parts = [p.strip() for p in re.split(r"[,;/]+", str(raw_v2 or "")) if p.strip() != ""]

    duration = ""
    ease_token = ""
    type_token = ""

    # Note: Check v2 parts first for duration (numeric) and ease/type strings
    for part in v2_parts:
        if re.fullmatch(r"-?\d+(?:\.\d+)?", part):
            if not duration:
                duration = part
        else:
            if not ease_token:
                ease_token = part
            elif not type_token:
                type_token = part.lower()

    # Note: Check v1 parts for extra duration or ease tokens (e.g. "1.2, .3" has duration ".3" in v1_parts[1:])
    for idx, part in enumerate(v1_parts):
        if re.fullmatch(r"-?\d+(?:\.\d+)?", part):
            # Note: Skip primary target zoom/coord if it's the first item and a duration wasn't found yet
            if idx >= 1 and not duration:
                duration = part
        else:
            if not ease_token:
                ease_token = part
            elif not type_token:
                type_token = part.lower()

    base, parsed_type = split_ease_name_and_type(ease_token)
    final_type = parsed_type or type_token
    final_dur = clamp_beat_duration(duration, default="4", max_beats=15.0)
    return format_comma_values([base, final_type, final_dur])


def _stringify_val(val):
    """Converts JSON values to clean strings while keeping None/empty values blank."""
    # Note: Avoid turning None into the literal string "None"
    if val is None:
        return ""
    return str(val).strip()


def extract_event_values(event_name, event_val, song_scroll_speed=1.0):
    """
    Extracts the two primary string values based on event type:
    - Subtitle: value1, ""
    - Change Camera Zoom: value3, "value8/value9/value7"
    - Zoom: value1, value2
    - ZoomCamera / Tween events: primary value, "ease/type/beatduration"
    - SetCameraBop: rate, intensity
    - FocusCamera: char, "ease/type/beatduration"
    - PlayAnimation: target, anim
    - Scrollspeed: scroll * song_scroll_speed, duration
    - CinematicBars: upY, DownY
    """
    v1, v2 = "", ""
    lower_name = str(event_name).lower()

    if isinstance(event_val, dict):
        if event_name == "Subtitle" or lower_name == "subtitle":
            # Note: Keep subtitle text in v1 and leave v2 blank
            v1 = _stringify_val(event_val.get("value1", ""))
            v2 = ""
        elif event_name == "Change Camera Zoom" or lower_name == "changecamerazoom":
            # Note: Map value3 -> v1 and "value8/value9/value7" -> v2
            v1 = _stringify_val(event_val.get("value3", ""))
            v2 = format_comma_values([
                event_val.get("value8", ""),
                event_val.get("value9", ""),
                event_val.get("value7", ""),
            ])
        elif event_name == "Zoom" or lower_name == "zoom":
            # Note: Direct passthrough for Zoom event values
            v1 = _stringify_val(event_val.get("value1", ""))
            v2 = _stringify_val(event_val.get("value2", ""))
        elif event_name == "ZoomCamera":
            # Note: Extract zoom level and formatted "ease/type/beatduration"
            v1 = str(event_val.get("zoom", ""))
            v2 = format_tween_second_value("", "", event_dict=event_val)
        elif event_name == "FocusCamera":
            # Note: Extract target character and formatted "ease/type/beatduration"
            v1 = str(event_val.get("char", ""))
            v2 = format_tween_second_value("", "", event_dict=event_val)
        elif event_name == "SetCameraBop":
            # Note: Extract bop rate and intensity
            v1 = str(event_val.get("rate", ""))
            v2 = str(event_val.get("intensity", ""))
        elif event_name == "PlayAnimation":
            # Note: Extract target character and animation name
            v1 = str(event_val.get("target", ""))
            v2 = str(event_val.get("anim", ""))
        elif event_name == "Scrollspeed":
            # Note: Multiply scroll value by base song scroll speed
            raw_scroll = event_val.get("scroll", "")
            try:
                v1 = str(float(raw_scroll) * float(song_scroll_speed))
            except (ValueError, TypeError):
                v1 = str(raw_scroll)
            v2 = str(event_val.get("duration", ""))
        elif event_name == "CinematicBars":
            # Note: Extract upper and lower bar Y positions
            v1 = str(event_val.get("upY", ""))
            v2 = str(event_val.get("DownY", ""))
        elif event_name == "ScrollSpeed":
            # Note: Handle capitalized ScrollSpeed variant (no duration)
            raw_scroll = event_val.get("scroll", "")
            try:
                v1 = str(float(raw_scroll) * float(song_scroll_speed))
            except (ValueError, TypeError):
                v1 = str(raw_scroll)
            v2 = ""
        elif "tween" in lower_name:
            # Note: Handle tween dictionaries with "ease/type/beatduration" in v2
            ease_keys = ("duration", "beatDuration", "beats", "time", "ease", "easeDir", "easing", "type")
            primary_keys = [k for k in event_val.keys() if k not in ease_keys]
            v1 = str(event_val.get(primary_keys[0], "")) if primary_keys else ""
            v2 = format_tween_second_value("", "", event_dict=event_val)
        else:
            v1 = ""
            v2 = ""
    else:
        v1 = ""
        v2 = ""

    return v1, v2


def extract_notes_from_chart_data(chart_data, forced_diff=None):
    """
    Extracts the target note list and difficulty key from either:
    - V-Slice format: {"notes": {"hard": [...], "normal": [...]}}
    - Legacy/Psych format: {"song": {"notes": [{"sectionNotes": [...]}]}}
    """
    difficulty_priority = ["night", "erect", "hard", "normal", "easy"]
    notes_field = chart_data.get("notes")

    # Note: Case 1 - V-Slice dictionary of difficulties under "notes"
    if isinstance(notes_field, dict):
        if (
            forced_diff
            and forced_diff in notes_field
            and isinstance(notes_field[forced_diff], list)
            and len(notes_field[forced_diff]) > 0
        ):
            return forced_diff, notes_field[forced_diff], "vslice"

        for diff_key in difficulty_priority:
            if (
                diff_key in notes_field
                and isinstance(notes_field[diff_key], list)
                and len(notes_field[diff_key]) > 0
            ):
                return diff_key, notes_field[diff_key], "vslice"

        for k, v in notes_field.items():
            if isinstance(v, list) and len(v) > 0:
                return k, v, "vslice"

    # Note: Case 2 - Standard/Psych Engine format ({"song": {"notes": [...]}})
    song_obj = chart_data.get("song")
    if isinstance(song_obj, dict) and isinstance(song_obj.get("notes"), list):
        return forced_diff or "hard", song_obj["notes"], "psych"

    # Note: Case 3 - Top-level section list ({"notes": [{"sectionNotes": [...]}]})
    if isinstance(notes_field, list):
        return forced_diff or "hard", notes_field, "psych"

    return forced_diff, [], "vslice"


def normalize_psych_event_values(event_name, val1, val2):
    """
    Formats Psych/legacy tween events so v2 becomes "ease/type/beatduration"
    and v1 keeps the target value (e.g. target zoom or camera coordinates).
    """
    lower_name = str(event_name).lower().replace(" ", "")
    v1_str = str(val1).strip() if val1 is not None else ""
    v2_str = str(val2).strip() if val2 is not None else ""

    # Note: Preserve explicit Subtitle/Zoom/Change Camera Zoom mappings without tween rewriting
    if lower_name in ("subtitle", "zoom", "changecamerazoom"):
        return v1_str, ("" if lower_name == "subtitle" else v2_str)

    if "tween" in lower_name or event_name in ("ZoomCamera", "FocusCamera"):
        # Note: Keep primary target in v1 (e.g. "1.2" or "615, 165")
        v1_parts = [p.strip() for p in re.split(r"[,;/]+", v1_str) if p.strip() != ""]
        if "camzoom" in lower_name or "zoomtween" in lower_name:
            clean_v1 = v1_parts[0] if v1_parts else ""
        else:
            clean_v1 = ", ".join(v1_parts)

        clean_v2 = format_tween_second_value(v1_str, v2_str)
        return clean_v1, clean_v2

    return v1_str, v2_str


def parse_events_list(raw_events, scroll_speed):
    """Converts raw event dictionaries (V-Slice or Psych format) into formatted event strings."""
    parsed_events = []
    for ev in raw_events:
        if isinstance(ev, dict):
            # Note: V-Slice event format: {"t": ms, "e": name, "v": {...}}
            ev_time = float(ev.get("t", 0)) / 1000.0
            e_name = ev.get("e", "")
            e_val = ev.get("v", {})
            val1, val2 = extract_event_values(e_name, e_val, song_scroll_speed=scroll_speed)
            formatted_ev = f'{{{ev_time}}}: {{"{e_name}"}}: {{"{val1}"}}: {{"{val2}"}}'
            parsed_events.append((ev_time, formatted_ev))
        elif isinstance(ev, list) and len(ev) >= 2:
            # Note: Psych Engine event format: [time_ms, [[event_name, val1, val2], ...]]
            ev_time = float(ev[0]) / 1000.0
            sub_events = ev[1]
            if isinstance(sub_events, list):
                for sub in sub_events:
                    if isinstance(sub, list) and len(sub) >= 1:
                        e_name = str(sub[0])
                        raw_v1 = sub[1] if len(sub) > 1 else ""
                        raw_v2 = sub[2] if len(sub) > 2 else ""

                        # Note: If a psych event carries a dict or extra elements, map them cleanly
                        if isinstance(raw_v2, dict):
                            val1, val2 = extract_event_values(e_name, raw_v2, song_scroll_speed=scroll_speed)
                            if raw_v1 not in ("", None):
                                val1 = str(raw_v1)
                        else:
                            extra_tail = sub[3:] if len(sub) > 3 else []
                            combined_v2 = raw_v2
                            if extra_tail:
                                combined_v2 = format_comma_values([raw_v2] + list(extra_tail))
                            val1, val2 = normalize_psych_event_values(e_name, raw_v1, combined_v2)

                        formatted_ev = f'{{{ev_time}}}: {{"{e_name}"}}: {{"{val1}"}}: {{"{val2}"}}'
                        parsed_events.append((ev_time, formatted_ev))
    return parsed_events


def get_section_start_time_sec(section, section_index, default_bpm):
    """
    Determines the start time (in seconds) of a section.
    Uses explicit section start/time fields if present, otherwise estimates from
    sectionBeats / lengthInSteps and BPM (4 beats per bar, 4 steps per beat).
    """
    if isinstance(section, dict):
        for key in ("startTime", "time", "startMs", "t"):
            if key in section and isinstance(section[key], (int, float)):
                val = float(section[key])
                return val / 1000.0 if val > 1000 else val

        bpm = section.get("bpm") if section.get("changeBPM") else default_bpm
        try:
            bpm_val = float(bpm)
        except (ValueError, TypeError):
            bpm_val = 0.0

        if bpm_val > 0:
            if "sectionBeats" in section and isinstance(section["sectionBeats"], (int, float)):
                beats_per_section = float(section["sectionBeats"])
                return (section_index * beats_per_section * 60.0) / bpm_val
            steps = section.get("lengthInSteps", 16)
            try:
                steps_val = float(steps)
            except (ValueError, TypeError):
                steps_val = 16.0
            beats_per_section = steps_val / 4.0
            return (section_index * beats_per_section * 60.0) / bpm_val

    return 0.0


# Note: A chart where (almost) every note carries a boolean `true` (5th value in the note) is treated
# as if mustHitSection were ALWAYS true. This is the minimum share of notes that must carry it.
PER_NOTE_TRUE_RATIO = 0.75


def map_lane_to_target_note_id(raw_lane, is_must_hit_true):
    """
    Maps a raw chart lane (0-7) to the engine noteID, where the engine ALWAYS uses:
        1-4 = opponent, 5-8 = BF
    - mustHit True  (chart lanes 0-3 = BF, 4-7 = opponent):  0-3 -> 5-8, 4-7 -> 1-4
    - mustHit False (chart lanes 0-3 = opponent, 4-7 = BF):  0-3 -> 1-4, 4-7 -> 5-8
    """
    if is_must_hit_true:
        if 0 <= raw_lane <= 3:
            return raw_lane + 5
        elif 4 <= raw_lane <= 7:
            return raw_lane - 3
        return raw_lane + 1
    return raw_lane + 1


def chart_has_per_note_true(raw_sections, min_ratio=PER_NOTE_TRUE_RATIO):
    """True when (nearly) every real note in the chart carries a per-note boolean `true`."""
    total = 0
    flagged = 0
    for section in raw_sections:
        if not isinstance(section, dict) or not isinstance(section.get("sectionNotes"), list):
            continue
        for note in section["sectionNotes"]:
            if not isinstance(note, list) or len(note) < 3:
                continue
            try:
                if int(note[1]) < 0:
                    continue
            except (ValueError, TypeError):
                continue
            total += 1
            if any(isinstance(x, bool) and x for x in note[3:]):
                flagged += 1
    return total > 0 and (flagged / total) >= min_ratio


def process_single_chart(
    chart_file,
    metadata_file,
    song_folder,
    output_song_id,
    output_base_dir,
    forced_diff=None,
    extra_events_file=None,
):
    """Processes a single chart + optional metadata/events files and writes chart.txt, events.txt, metadata.txt."""
    print(f"Processing chart: {chart_file} -> {output_base_dir}/{output_song_id}")

    # Note: Load main chart JSON
    try:
        chart_data = parse_lenient_json(chart_file)
    except Exception as e:
        print(f"Failed to read chart {chart_file}: {e}")
        return

    # Note: Load optional metadata JSON
    meta_data = {}
    if metadata_file and os.path.exists(metadata_file):
        try:
            meta_data = parse_lenient_json(metadata_file)
        except Exception as e:
            print(f"Failed to read metadata {metadata_file}: {e}")

    # Note: Extract notes and detect chart schema (vslice vs psych)
    selected_diff, raw_notes_data, chart_format = extract_notes_from_chart_data(
        chart_data, forced_diff=forced_diff
    )

    # Note: Determine scroll speed (from chart root, difficulty map, or song object)
    song_obj = chart_data.get("song") if isinstance(chart_data.get("song"), dict) else {}
    scroll_speed_val = chart_data.get("scrollSpeed", song_obj.get("speed", 1.0))
    scroll_speed = 1.0

    if isinstance(scroll_speed_val, dict):
        if selected_diff and selected_diff in scroll_speed_val:
            scroll_speed = scroll_speed_val[selected_diff]
        elif "default" in scroll_speed_val:
            scroll_speed = scroll_speed_val["default"]
        else:
            scroll_speed = next(iter(scroll_speed_val.values()), 1.0)
    else:
        scroll_speed = scroll_speed_val

    # Note: Extract metadata fields (preferring metadata.json, falling back to chart's "song" object)
    song_name = meta_data.get("songName", song_obj.get("song", output_song_id))

    bpm = 0
    if "timeChanges" in meta_data and len(meta_data["timeChanges"]) > 0:
        bpm = meta_data["timeChanges"][0].get("bpm", 0)
    elif "bpm" in meta_data:
        bpm = meta_data.get("bpm", 0)
    elif "bpm" in song_obj:
        bpm = song_obj.get("bpm", 0)

    p1 = (
        meta_data.get("playData", {}).get("characters", {}).get("player")
        or song_obj.get("player1")
        or "bf"
    )
    p2 = (
        meta_data.get("playData", {}).get("characters", {}).get("opponent")
        or song_obj.get("player2")
        or "dad"
    )
    gf = (
        meta_data.get("playData", {}).get("characters", {}).get("girlfriend")
        or song_obj.get("gfVersion")
        or song_obj.get("player3")
        or "gf"
    )
    stage = (
        meta_data.get("playData", {}).get("stage")
        or song_obj.get("stage")
        or "stage"
    )
    noteskin = (
        meta_data.get("playData", {}).get("noteStyle")
        or song_obj.get("arrowSkin")
        or "default"
    )

    metadata_str = (
        f"{{{song_name}}}: {{{bpm}}}: {{{scroll_speed}}}: {{{p1}}}: {{{p2}}}: "
        f"{{{gf}}}: {{{stage}}}: {{{noteskin}}}"
    )

    # Note: Collect events from chart JSON (and standalone events.json if present)
    raw_events = []
    if isinstance(chart_data.get("events"), list):
        raw_events.extend(chart_data["events"])
    if isinstance(song_obj.get("events"), list):
        raw_events.extend(song_obj["events"])

    if extra_events_file and os.path.exists(extra_events_file):
        try:
            ev_json = parse_lenient_json(extra_events_file)
            if isinstance(ev_json.get("events"), list):
                raw_events.extend(ev_json["events"])
            elif isinstance(ev_json.get("song"), dict) and isinstance(ev_json["song"].get("events"), list):
                raw_events.extend(ev_json["song"]["events"])
        except Exception as e:
            print(f"Failed to read extra events file {extra_events_file}: {e}")

    parsed_events = parse_events_list(raw_events, scroll_speed)

    # Note: Convert notes into {time}: {noteID}: {customnote}: {holdlenght}
    # Target engine mapping: noteID 1-4 = opponent notes, noteID 5-8 = BF notes
    parsed_chart_entries = []
    key_count = 4

    if chart_format == "vslice":
        # Note: V-Slice note format: {"t": ms, "d": lane, "l": hold_ms, "k": custom_note}
        for note in raw_notes_data:
            note_time = float(note.get("t", 0)) / 1000.0
            raw_lane = int(note.get("d", 0))
            hold_len = note.get("l", 0)
            custom_note = note.get("k", "")

            # Note: V-Slice lanes are 0-3 = BF, 4-7 = opponent -> engine 5-8 = BF, 1-4 = opponent
            if raw_lane >= key_count:
                note_id = (raw_lane - key_count) + 1
            else:
                note_id = raw_lane + key_count + 1

            chart_entry = f"{{{note_time}}}: {{{note_id}}}: {{{custom_note}}}: {{{hold_len}}}"
            parsed_chart_entries.append((note_time, chart_entry))
    else:
        # Note: Section-based format supporting per-note boolean flags, mustHitSection, and old builds
        prev_must_hit = None
        # Note: Charts with a per-note `true` on every note behave as if mustHitSection is always true
        per_note_true_chart = chart_has_per_note_true(raw_notes_data)
        for sec_idx, section in enumerate(raw_notes_data):
            if not isinstance(section, dict):
                continue

            has_must_hit = "mustHitSection" in section
            must_hit_val = bool(section.get("mustHitSection")) if has_must_hit else None

            # Note: Add "Focus Camera" event whenever mustHitSection changes from the previous section
            if has_must_hit and must_hit_val != prev_must_hit:
                cam_val = "0" if must_hit_val else "1"
                sec_start_time = get_section_start_time_sec(section, sec_idx, bpm)
                focus_ev_str = f'{{{sec_start_time}}}: {{"Focus Camera"}}: {{"{cam_val}"}}: {{""}}'
                parsed_events.append((sec_start_time, focus_ev_str))
                prev_must_hit = must_hit_val
            elif not has_must_hit:
                prev_must_hit = None

            section_notes = section.get("sectionNotes")
            if not isinstance(section_notes, list):
                continue

            for note in section_notes:
                if not isinstance(note, list) or len(note) < 3:
                    continue
                note_time = float(note[0]) / 1000.0
                raw_lane = int(note[1])
                hold_len = note[2]

                # Note: Skip event notes stored in lane -1
                if raw_lane < 0:
                    continue

                # Note: Separate per-note boolean flags (e.g. MILF's `true`) from custom note strings
                note_bool_flag = None
                custom_note = ""
                for extra_item in note[3:]:
                    if isinstance(extra_item, bool):
                        note_bool_flag = extra_item
                    elif extra_item is not None and custom_note == "":
                        custom_note = str(extra_item)

                if per_note_true_chart:
                    # Note: Per-note `true` chart -> always treated as mustHitSection = true
                    note_id = map_lane_to_target_note_id(raw_lane, is_must_hit_true=True)
                elif has_must_hit:
                    # Note: Normal chart -> the section's mustHitSection decides the side for every note
                    note_id = map_lane_to_target_note_id(raw_lane, is_must_hit_true=must_hit_val)
                elif note_bool_flag is not None:
                    note_id = map_lane_to_target_note_id(raw_lane, is_must_hit_true=note_bool_flag)
                else:
                    note_id = raw_lane + 1

                chart_entry = f"{{{note_time}}}: {{{note_id}}}: {{{custom_note}}}: {{{hold_len}}}"
                parsed_chart_entries.append((note_time, chart_entry))

    # Note: Sort events and notes chronologically by time
    parsed_events.sort(key=lambda x: x[0])
    events_str = " ".join([e[1] for e in parsed_events])

    parsed_chart_entries.sort(key=lambda x: x[0])
    chart_str = " ".join([e[1] for e in parsed_chart_entries])

    # Note: Write output files
    out_folder = os.path.join(output_base_dir, output_song_id)
    os.makedirs(out_folder, exist_ok=True)

    with open(os.path.join(out_folder, "chart.txt"), "w", encoding="utf-8") as f:
        f.write(chart_str)

    with open(os.path.join(out_folder, "events.txt"), "w", encoding="utf-8") as f:
        f.write(events_str)

    with open(os.path.join(out_folder, "metadata.txt"), "w", encoding="utf-8") as f:
        f.write(metadata_str)


def find_metadata_file(search_dirs, prefix, suffix, song_folder):
    """Searches candidate directories for a matching metadata JSON file."""
    # Note: Check explicit candidate filenames first across all search directories
    for m_dir in search_dirs:
        if not m_dir or not os.path.isdir(m_dir):
            continue

        meta_candidates = [
            os.path.join(m_dir, f"{prefix}-metadata{suffix}.json"),
            os.path.join(m_dir, f"{prefix}-metadata.json"),
            os.path.join(m_dir, f"{prefix}-meta{suffix}.json"),
            os.path.join(m_dir, f"{prefix}-meta.json"),
            os.path.join(m_dir, f"{song_folder}-metadata{suffix}.json"),
            os.path.join(m_dir, f"{song_folder}-metadata.json"),
            os.path.join(m_dir, f"{song_folder}-meta{suffix}.json"),
            os.path.join(m_dir, f"{song_folder}-meta.json"),
            os.path.join(m_dir, "meta.json"),
            os.path.join(m_dir, "metadata.json"),
        ]
        for cand in meta_candidates:
            if os.path.exists(cand):
                return cand

        # Note: Fallback - match any JSON containing "meta" in its filename
        for f in os.listdir(m_dir):
            lower_f = f.lower()
            if ("metadata" in lower_f or "meta" in lower_f) and lower_f.endswith(".json"):
                return os.path.join(m_dir, f)

    return None


def _is_ignored_song_json(filename):
    """Returns True for unneeded JSON files such as manifest.json."""
    # Note: Skip manifest.json in newer gameplay/songs/<songname> folders
    return filename.lower() == "manifest.json"


def _has_song_json_files(directory):
    """Returns True when a directory directly contains at least one non-ignored JSON file."""
    # Note: Verify the target path is a folder before listing files
    if not os.path.isdir(directory):
        return False
    # Note: Ignore manifest.json so it does not falsely count as a song/chart JSON
    return any(
        f.lower().endswith(".json") and not _is_ignored_song_json(f)
        for f in os.listdir(directory)
        if os.path.isfile(os.path.join(directory, f))
    )


def _get_song_subfolders(song_path):
    """Returns existing charts/ and data/ subfolders inside a song folder in search order."""
    # Note: Check charts/ first for backward compatibility, then data/
    subfolders = []
    for name in ("charts", "data"):
        candidate = os.path.join(song_path, name)
        if os.path.isdir(candidate):
            subfolders.append(candidate)
    return subfolders


def process_song_directory(song_folder, search_dir, fallback_meta_dirs, output_base_dir):
    """
    Scans a song directory for charts:
    1) Explicit V-Slice chart files (*-chart*.json)
    2) Split difficulty files (night.json, erect.json, hard.json, normal.json, easy.json) using priority order
    3) Generic non-meta/non-events JSON fallback
    """
    if not os.path.isdir(search_dir):
        return

    # Note: Filter out manifest.json up front so it is never treated as a chart, metadata, or fallback JSON
    files = [f for f in os.listdir(search_dir) if not _is_ignored_song_json(f)]
    difficulty_priority = ["night", "erect", "hard", "normal", "easy"]
    chart_pattern = re.compile(r"^(.*?)-?chart(.*)\.json$", re.IGNORECASE)

    # Note: Check if a standalone events.json exists in the folder
    extra_events_file = None
    for f in files:
        if f.lower() == "events.json":
            extra_events_file = os.path.join(search_dir, f)
            break

    chart_files_found = {}
    meta_files_found = set()

    # Note: Track metadata files so they are never treated as charts
    for f in files:
        if f.endswith(".json") and "meta" in f.lower():
            meta_files_found.add(f)

    # Note: 1) Look for explicit V-Slice *-chart*.json files first
    for f in files:
        if not f.endswith(".json"):
            continue
        match = chart_pattern.match(f)
        if match:
            prefix = match.group(1)
            suffix = match.group(2)
            song_id = f"{prefix}{suffix}" if prefix else f"{song_folder}{suffix}"

            chart_files_found[song_id] = {
                "chart_file": os.path.join(search_dir, f),
                "prefix": prefix if prefix else song_folder,
                "suffix": suffix,
                "forced_diff": None,
            }

    # Note: 2) Look for per-difficulty JSON files in priority order
    if not chart_files_found:
        lower_to_actual = {f.lower(): f for f in files if f.endswith(".json")}
        for diff in difficulty_priority:
            target_filename = f"{diff}.json"
            if target_filename in lower_to_actual:
                actual_file = lower_to_actual[target_filename]
                chart_files_found[song_folder] = {
                    "chart_file": os.path.join(search_dir, actual_file),
                    "prefix": song_folder,
                    "suffix": "",
                    "forced_diff": diff,
                }
                break

    # Note: 3) Fallback - pick first JSON that isn't metadata or events.json
    if not chart_files_found:
        for f in sorted(files):
            lower_f = f.lower()
            if (
                f.endswith(".json")
                and f not in meta_files_found
                and lower_f != "events.json"
            ):
                chart_files_found[song_folder] = {
                    "chart_file": os.path.join(search_dir, f),
                    "prefix": song_folder,
                    "suffix": "",
                    "forced_diff": None,
                }
                break

    if not chart_files_found:
        print(f"No valid chart JSON found in {search_dir}")
        return

    # Note: Normalize fallback_meta_dirs to a deduplicated list so metadata/events can live in sibling folders
    meta_dirs = [search_dir]
    if isinstance(fallback_meta_dirs, (list, tuple)):
        for extra_dir in fallback_meta_dirs:
            if extra_dir and extra_dir not in meta_dirs:
                meta_dirs.append(extra_dir)
    elif fallback_meta_dirs and fallback_meta_dirs != search_dir:
        meta_dirs.append(fallback_meta_dirs)

    # Note: If no events.json was next to the chart, check fallback folders (e.g. charts/ or data/)
    if not extra_events_file:
        for m_dir in meta_dirs[1:]:
            if os.path.isdir(m_dir):
                cand_events = os.path.join(m_dir, "events.json")
                if os.path.isfile(cand_events):
                    extra_events_file = cand_events
                    break

    # Note: Process each matched chart
    for song_id, info in chart_files_found.items():
        metadata_file = find_metadata_file(
            search_dirs=meta_dirs,
            prefix=info["prefix"],
            suffix=info["suffix"],
            song_folder=song_folder,
        )

        process_single_chart(
            chart_file=info["chart_file"],
            metadata_file=metadata_file,
            song_folder=song_folder,
            output_song_id=song_id,
            output_base_dir=output_base_dir,
            forced_diff=info["forced_diff"],
            extra_events_file=extra_events_file,
        )


def convert_vslice_charts():
    """
    Reads song directories from:
      - gameplay/songs/<songname>/ (and charts/ or data/ subfolders)
      - data/songs/<songname>/ (and charts/ or data/ subfolders)
      - songs/<songname>/charts/ or songs/<songname>/data/
    and exports charts to extracteddata/.
    """
    output_base_dir = "extracteddata"

    # Note: Include gameplay/songs first so newer song folders are scanned alongside legacy directories
    source_roots = [
        ("gameplay_songs", os.path.join("gameplay", "songs"), "auto"),
        ("data_songs", os.path.join("data", "songs"), "auto"),
        ("songs_charts", "songs", True),
    ]

    found_any_root = False
    seen_song_paths = set()

    for _, root_dir, charts_mode in source_roots:
        if not os.path.exists(root_dir):
            print(f"Directory '{root_dir}' does not exist (skipping).")
            continue

        found_any_root = True

        for song_folder in sorted(os.listdir(root_dir)):
            song_path = os.path.join(root_dir, song_folder)
            if not os.path.isdir(song_path):
                continue

            # Note: Skip duplicate song folders reached via symlinks or overlapping roots
            real_song_path = os.path.realpath(song_path)
            if real_song_path in seen_song_paths:
                continue
            seen_song_paths.add(real_song_path)

            subfolders = _get_song_subfolders(song_path)

            if charts_mode is True:
                # Note: Legacy songs/<songname>/ layout checks charts/ first, then data/
                if subfolders:
                    target_dir = subfolders[0]
                    fallback_dirs = [song_path] + subfolders[1:]
                    process_song_directory(
                        song_folder=song_folder,
                        search_dir=target_dir,
                        fallback_meta_dirs=fallback_dirs,
                        output_base_dir=output_base_dir,
                    )
                else:
                    print(f"No 'charts' or 'data' subfolder found in {song_path}")
            elif charts_mode == "auto":
                # Note: Prefer direct JSONs in <songname>/, otherwise fall back to charts/ or data/
                if _has_song_json_files(song_path):
                    process_song_directory(
                        song_folder=song_folder,
                        search_dir=song_path,
                        fallback_meta_dirs=subfolders,
                        output_base_dir=output_base_dir,
                    )
                elif subfolders:
                    target_dir = subfolders[0]
                    fallback_dirs = [song_path] + subfolders[1:]
                    process_song_directory(
                        song_folder=song_folder,
                        search_dir=target_dir,
                        fallback_meta_dirs=fallback_dirs,
                        output_base_dir=output_base_dir,
                    )
                else:
                    print(f"No valid chart JSON found in {song_path}")

    if not found_any_root:
        print("Neither 'gameplay/songs', 'data/songs', nor 'songs' directory exists.")
        return

    print("V-Slice chart conversion finished.")


if __name__ == "__main__":
    convert_vslice_charts()
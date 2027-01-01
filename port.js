// The "Port" window: converts charts, stages, characters, weeks and noteskins with the Python scripts in converters/
// (run in the browser by Pyodide) and adds the results to the project.
(() => {
  const PYODIDE = "https://cdn.jsdelivr.net/pyodide/v0.26.4/full/";
  const BG_SPRITE = "Game//Background";
  const SONG_SPRITE = "Game//SongPlayer";
  const BLANK_EVENT = '{1.0}: {"Blank Event"}: {""}: {""} ';

  // Calls the converter scripts. Kept small so the scripts themselves stay untouched.
  const GLUE = `
import os, io, json, glob, shutil, contextlib, songsdata, stages, songs as audio

def reset():
    os.chdir("/")
    shutil.rmtree("/work", ignore_errors=True)
    os.makedirs("/work")
    os.chdir("/work")

def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read().strip()

def charts():
    out = []
    for folder in sorted(glob.glob("out/**/metadata.txt", recursive=True)):
        folder = os.path.dirname(folder)
        chart = read(folder + "/chart.txt")
        if chart:
            out.append({"id": os.path.basename(folder), "chart": chart,
                        "meta": read(folder + "/metadata.txt"), "events": read(folder + "/events.txt")})
    return out

def chart_folder():
    dirs = {r for r, _, files in os.walk("in") if any(f.lower().endswith(".json") for f in files)}
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        for i, d in enumerate(sorted(dirs)):
            base, parent = os.path.basename(d), os.path.dirname(d)
            nested = base in ("charts", "data") and parent != "in"
            if nested and parent in dirs and songsdata._has_song_json_files(parent):
                continue
            if base == "data" and os.path.join(parent, "charts") in dirs:
                continue
            name = os.path.basename(parent) if nested else base
            fallback = [parent] if nested else [d + "/charts", d + "/data"]
            try:
                songsdata.process_song_directory(name, d, fallback, "out/%d" % i)
            except Exception as e:
                print("Failed: %s: %s" % (d, e))
    return json.dumps({"songs": charts(), "log": log.getvalue()})

def chart_single(name):
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        songsdata.process_single_chart("chart.json", "metadata.json", name, name, "out")
    return json.dumps({"songs": charts(), "log": log.getvalue()})

def audio_jobs():
    audio.__file__ = "/work/songs.py"
    with contextlib.redirect_stdout(io.StringIO()):
        audio.process_songs()
    found = {}
    for path in glob.glob("/work/extractedsongs/*/*.mp3"):
        song = os.path.basename(os.path.dirname(path))
        kind = os.path.basename(path).split("_")[0].lower()
        if kind in ("inst", "voices"):
            with open(path) as f:
                found.setdefault(song, {}).setdefault(kind, []).extend(json.load(f))
    folders = [n.lower() for n, _ in audio._discover_song_folders("/work")]
    return json.dumps({"songs": found, "folders": folders})

def analyze():
    result, log = [], io.StringIO()
    with contextlib.redirect_stdout(log):
        for name, path, hx in stages.discover_stage_entries(stages.STAGES_DIR):
            try:
                found = {}
                for s in stages.parse_stage_data(name, path, hx_path=hx)[1]:
                    asset = str(s["texture"]).split(":")[-1].replace("\\\\", "/").lstrip("/")
                    key = name + "_" + os.path.basename(os.path.normpath(asset))
                    found[key] = {"name": key, "path": asset,
                                  "animated": bool(s["anim_prefix"]) and not s["static"]}
                result.append({"stage": name, "sprites": list(found.values())})
            except Exception as e:
                print("Failed to read stage '%s': %s" % (name, e))
    return json.dumps({"stages": result, "log": log.getvalue()})

def convert():
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        stages.convert_stages()
    result = [{"stage": os.path.basename(p)[:-4], "data": read(p),
               "camera": read("extractedstagescameras/" + os.path.basename(p))}
              for p in sorted(glob.glob("extractedstagesdata/*.txt"))]
    return json.dumps({"stages": result, "images": sorted(os.listdir("extractedstages")), "log": log.getvalue()})

def convert_characters():
    import sys, runpy, types, subprocess, concurrent.futures, characters
    # The browser has no processes: atlas.py runs inside this interpreter, on one worker.
    concurrent.futures.ProcessPoolExecutor = None
    os.cpu_count = lambda: 1
    def run_atlas(cmd, cwd=None, check=False):
        old, argv = os.getcwd(), sys.argv
        os.chdir(cwd)
        sys.argv = cmd[1:]
        try:
            runpy.run_path(os.path.abspath(cmd[1]), run_name="__main__")
        except SystemExit as e:
            if e.code:
                raise subprocess.CalledProcessError(e.code, cmd)
        finally:
            os.chdir(old)
            sys.argv = argv
    characters.subprocess = types.SimpleNamespace(run=run_atlas, CalledProcessError=subprocess.CalledProcessError)
    original = getattr(characters, "_original", characters.process_character)
    characters._original = original
    def safe(path, played=None):
        try:
            original(path, played)
        except Exception as e:
            print("Failed: %s: %s" % (path, e))
    characters.process_character = safe
    # A spritesheet at the exact path wins over another character's atlas found nearby.
    detect = getattr(characters, "_detect", characters.has_animation_json)
    characters._detect = detect
    def has_atlas(asset):
        base = asset.split(":")[-1].replace("\\\\", "/")
        for root in ("images", "shared/images", "shared"):
            stem = os.path.join(root, base)
            if os.path.isfile(stem + ".png") and os.path.isfile(stem + ".xml"):
                return None
        found = detect(asset)
        if not found:
            return None
        parts = [p for p in base.lower().split("/")[-2:] if p not in ("characters", "images", "shared")]
        folders = os.path.dirname(found).replace(os.sep, "/").lower().split("/")
        return found if set(parts) & set(folders) else None
    characters.has_animation_json = has_atlas
    log = io.StringIO()
    with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        characters.main()
    images = sorted(glob.glob("extractedcharacters/*.png"))
    result = []
    for path in sorted(glob.glob("extractedcharactersdata/*.txt")):
        name = os.path.basename(path)[:-4]
        result.append({"name": name, "data": read(path),
                       "costumes": [os.path.basename(p) for p in images if os.path.basename(p).startswith(name + "#")]})
    return json.dumps({"characters": result, "log": log.getvalue()})

def convert_icons():
    import icons
    # Some mods keep other JSON files (lists and so on) among the characters: they have no icon.
    original = getattr(icons, "_parse", icons.parse_vslice_health_icon)
    icons._parse = original
    icons.parse_vslice_health_icon = lambda data, name: original(data, name) if isinstance(data, dict) else None
    with contextlib.redirect_stdout(io.StringIO()) as log:
        icons.process_character_icons()
    print(log.getvalue())
    return json.dumps(sorted(os.listdir("extractedicons")) if os.path.isdir("extractedicons") else [])

def convert_replace():
    import replace
    # No FFmpeg here: remember which file each sound comes from, the page encodes the MP3.
    class Audio(replace.AudioSegment):
        from_ogg = from_wav = from_mp3 = classmethod(lambda cls, path: cls([path]))
    replace.AudioSegment = Audio
    replace.__file__ = os.path.abspath("replace.py")  # it looks for the mod next to itself
    with contextlib.redirect_stdout(io.StringIO()) as log:
        replace.process_replace_assets()
    out = "extractedreplace"
    found = sorted(os.listdir(out))
    result = []
    for txt in (f for f in found if f.endswith(".txt")):
        name = txt[:-4]
        for file in (f for f in found if f != txt and os.path.splitext(f)[0] == name):
            entry = {"name": name, "file": file, "sprites": read(os.path.join(out, txt)).split()}
            if file.endswith(".mp3"):
                entry["sources"] = [os.path.relpath(s)
                                    for s in json.loads(read(os.path.join(out, file)))]
            result.append(entry)
    return json.dumps({"assets": result, "log": log.getvalue()})

def convert_modchart(bpm):
    import modcharts
    chosen = []
    # Charts that branch on something (a character, say) ask which: the first option is taken.
    def first_option(prompt):
        chosen.append(prompt.strip().split(" [")[0])
        return ""
    modcharts.input = first_option
    modcharts.ask_bpm = lambda name: bpm or modcharts.DEFAULT_BPM
    modcharts.__file__ = os.path.abspath("modcharts.py")  # it converts what is next to itself
    with contextlib.redirect_stdout(io.StringIO()) as log:
        modcharts.main()
    out = glob.glob("convertedmodcharts/*.txt")
    return json.dumps({"text": read(out[0]) if out else "", "log": log.getvalue(), "chosen": chosen})

def convert_weeks():
    import weeks
    with contextlib.redirect_stdout(io.StringIO()) as log:
        weeks.convert_weeks_and_levels()
    result = [{"name": os.path.basename(p)[:-4], "lines": read(p).splitlines()}
              for p in sorted(glob.glob("extractedweeksdata/*.txt")) if os.path.basename(p) != "songorder.txt"]
    images = sorted(os.listdir("extractedweeks")) if os.path.isdir("extractedweeks") else []
    return json.dumps({"weeks": result, "images": images, "log": log.getvalue()})

def convert_mod_noteskins():
    import noteskins
    with contextlib.redirect_stdout(io.StringIO()) as log:
        noteskins.process_notestyles()
    files = sorted(os.listdir(noteskins.OUTPUT_DIR)) if os.path.isdir(noteskins.OUTPUT_DIR) else []
    out = noteskins.SPLASH_OUTPUT_DIR
    splashes = sorted(os.listdir(out)) if os.path.isdir(out) else []
    return json.dumps({"files": files, "splashes": splashes, "log": log.getvalue()})

def convert_splash(skin):
    import noteskins
    os.makedirs(noteskins.SPLASH_OUTPUT_DIR, exist_ok=True)
    with contextlib.redirect_stdout(io.StringIO()) as log:
        noteskins.extract_splashes(skin, {"noteSplash": {"assetPath": "splash"}})
    return json.dumps({"files": sorted(os.listdir(noteskins.SPLASH_OUTPUT_DIR)), "log": log.getvalue()})

def convert_noteskin(skin):
    import re, noteskins
    root = noteskins.parse_xml("images/noteskin.xml")
    if root is None:
        raise ValueError("That XML could not be read.")
    # There is no noteskin JSON here, so the animations are recognised by their XML names.
    names = {}
    for sub in root.findall("SubTexture"):
        full = sub.attrib.get("name", "")
        base = re.sub(r"\\d{4}$", "", full)
        if base == full:
            base = re.sub(r"\\d+$", "", full)
        key = re.sub(r"instance\\d*$", "", re.sub(r"[\\s_\\-]", "", base.lower()))
        names.setdefault(key, base)
    data = {}
    for d, color in (("left", "purple"), ("down", "blue"), ("up", "green"), ("right", "red")):
        c = "(?:%s|%s%s)" % (color, d, "|pruple" if d == "left" else "")
        for kind, pattern in (
                ("Static", "arrow{d}|static{d}|{d}static|arrowstatic{d}"),
                ("Press", "{d}press(?:ed)?|press(?:ed)?{d}"),
                ("Confirm", "{d}confirm|confirm{d}"),
                ("Note", "{color}|{color}alone|{color}note|note{d}|{d}"),
                ("Hold", "{c}(?:holdpiece|hold)"),
                ("HoldEnd", "{c}(?:holdend|endhold|holdtail)")):
            regex = pattern.format(d=d, color=color, c=c)
            found = next((v for k, v in names.items() if re.fullmatch(regex, k)), None)
            if found:
                data[d + kind] = {"prefix": found}
    os.makedirs(noteskins.OUTPUT_DIR, exist_ok=True)
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        noteskins.extract_strumline_and_notes(skin, {"note": {"assetPath": "noteskin", "scale": 0.7, "data": data}})
    return json.dumps({"files": sorted(os.listdir(noteskins.OUTPUT_DIR)), "log": log.getvalue()})
`;

  const el = (tag, props = {}, ...children) => {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...children);
    return node;
  };
  const dialog = el("dialog", {id: "port"});
  document.body.appendChild(dialog);
  let status;
  const say = text => { status.textContent = text; };

  let python;
  const loadPython = () => python || (python = (async () => {
    say("Loading the converter (the first time takes a while)…");
    if (!window.loadPyodide) {
      await new Promise((resolve, reject) => document.head.append(el("script", {
        src: `${PYODIDE}pyodide.js`, onload: resolve,
        onerror: () => reject(new Error("Could not download the converter. Check your internet connection."))
      })));
    }
    const py = await window.loadPyodide({indexURL: PYODIDE});
    await py.loadPackage("Pillow");
    py.FS.mkdirTree("/lib/port");
    for (const name of ["songsdata.py", "stages.py", "songs.py", "pydub.py", "characters.py", "atlas.py", "noteskins.py", "icons.py", "weeks.py", "replace.py", "modcharts.py"]) {
      const response = await fetch(`converters/${name}`, {cache: "no-store"});
      if (!response.ok) throw new Error(`converters/${name}: status ${response.status}`);
      py.FS.writeFile(`/lib/port/${name}`, await response.text());
    }
    py.runPython(`import sys; sys.path.insert(0, "/lib/port")`);
    py.runPython(GLUE);
    return py;
  })().catch(error => { python = null; throw error; }));

  const call = (py, name, ...args) => {
    const fn = py.globals.get(name);
    try { return fn(...args); } finally { fn.destroy(); }
  };
  const write = async (py, path, file) => {
    const full = `/work/${path}`;
    py.FS.mkdirTree(full.slice(0, full.lastIndexOf("/")));
    py.FS.writeFile(full, new Uint8Array(await file.arrayBuffer()));
  };

  // Window pieces
  const button = (label, onClick) => el("button", {textContent: label, onclick: onClick});
  const run = (label, task) => {
    const node = button(label, async () => {
      node.disabled = true;
      try { await task(); } catch (error) { console.error(error); say(`Failed: ${error.message}`); }
      node.disabled = false;
    });
    return node;
  };
  const page = (title, back, ...content) => {
    status = el("p", {className: "note"});
    dialog.replaceChildren(el("h2", {textContent: title}), ...content, status,
      el("div", {className: "actions"}, ...(back ? [button("Back", back)] : []), button("Close", () => dialog.close())));
  };
  const drop = (label, accept, onFile, folder = false, multiple = false) => {
    const input = el("input", {type: "file", accept, webkitdirectory: folder, multiple});
    const name = el("div");
    const zone = el("label", {className: "drop"}, label, input, name);
    const set = files => {
      if (!files.length) return;
      name.textContent = `✓ ${folder || files.length > 1 ? `${files.length} files` : files[0].name}`;
      zone.classList.add("filled");
      onFile(folder || multiple ? [...files] : files[0]);
    };
    input.onchange = () => set(input.files);
    zone.ondragleave = () => zone.classList.remove("over");
    zone.ondrop = event => {
      zone.classList.remove("over");
      // Folders are chosen by clicking: browsers don't hand over dropped folders as files.
      if (!folder) set(event.dataTransfer.files);
    };
    return zone;
  };
  // Project access
  const project = () => {
    const vm = window.vm;
    if (!vm?.runtime.targets.length) throw new Error("The project is still loading.");
    return vm;
  };
  const plain = text => text.replace(/\uFE0F/g, "");
  const list = name => {
    for (const target of project().runtime.targets.filter(t => t.isOriginal)) {
      const found = Object.values(target.variables).find(v => v.type === "list" && plain(v.name) === plain(name));
      if (found) return found;
    }
    throw new Error(`The project has no "${name}" list.`);
  };
  const push = (target, item) => {
    target.value = [...target.value, item];
    target._monitorUpToDate = false;
  };
  const changed = () => {
    project().runtime.emitProjectChanged();
    project().emitWorkspaceUpdate();
  };

  // Audio: decoded by the browser, voices mixed together, saved as 64k MP3 like songs.py does.
  const RATE = 44100;
  const loadEncoder = () => window.lamejs ? Promise.resolve() : new Promise((resolve, reject) =>
    document.head.append(el("script", {
      src: "https://cdn.jsdelivr.net/npm/lamejs@1.2.1/lame.min.js", onload: resolve,
      onerror: () => reject(new Error("Could not download the MP3 encoder. Check your internet connection."))
    })));
  const toMp3 = async files => {
    await loadEncoder();
    const context = new OfflineAudioContext(2, 1, RATE);
    const tracks = [];
    for (const file of files) {
      try { tracks.push(await context.decodeAudioData(await file.arrayBuffer())); }
      catch { throw new Error("This browser could not read one of the audio files."); }
    }
    const length = Math.max(...tracks.map(t => t.length));
    // Mono only: lamejs turns 64k stereo into near silence (it can't resample as LAME would).
    const mix = new Float32Array(length);
    for (const track of tracks) {
      for (let c = 0; c < track.numberOfChannels; c++) {
        const data = track.getChannelData(c);
        for (let i = 0; i < data.length; i++) mix[i] += data[i] / track.numberOfChannels;
      }
    }
    const pcm = new Int16Array(length);
    for (let i = 0; i < length; i++) pcm[i] = Math.max(-1, Math.min(1, mix[i])) * 32767;
    const encoder = new window.lamejs.Mp3Encoder(1, RATE, 64);
    const parts = [];
    for (let i = 0; i < length; i += 1152) {
      parts.push(encoder.encodeBuffer(pcm.subarray(i, i + 1152)));
      if (i % (1152 * 500) === 0) await new Promise(r => setTimeout(r)); // keep the page responsive
    }
    parts.push(encoder.flush());
    return {bytes: new Uint8Array(await new Blob(parts).arrayBuffer()), length};
  };

  // Songs
  const originals = () => project().runtime.targets.filter(t => t.isOriginal);
  const songSprite = () => {
    const sprite = originals().find(t => !t.isStage && t.getName() === SONG_SPRITE);
    if (!sprite) throw new Error(`The project has no "${SONG_SPRITE}" sprite.`);
    return sprite;
  };
  // Sound names follow whatever the project's existing Inst_ sounds do.
  const soundId = name => {
    const styles = [n => n, n => n.toLowerCase(), n => n.toLowerCase().replace(/[()]/g, "").trim().replace(/\s+/g, "-")];
    const existing = new Set(originals().flatMap(t => t.getSounds().map(s => s.name)));
    const score = style => list("📊Songs").value.filter(n => existing.has(`Inst_${style(String(n))}`)).length;
    return styles.reduce((best, style) => score(style) > score(best) ? style : best)(name);
  };
  const addSound = async (targetId, name, {bytes, length}) => {
    const vm = project();
    const target = vm.runtime.getTargetById(targetId);
    const storage = vm.runtime.storage;
    const asset = storage.createAsset(storage.AssetType.Sound, storage.DataFormat.MP3, bytes, null, true);
    const old = target.getSounds().findIndex(s => s.name === name);
    if (old !== -1) target.deleteSound(old);
    await vm.addSound({name, asset, assetId: asset.assetId, md5: `${asset.assetId}.mp3`,
      dataFormat: "mp3", format: "", rate: RATE, sampleCount: length}, targetId);
  };

  // song = {id, chart, meta, events, inst: [files], voices: [files]}
  const lengthField = () => {
    const input = el("input", {type: "number", min: 0, step: "any"});
    return [el("label", {className: "field"}, "Length in seconds (optional, used without an instrumental)", input), input];
  };
  // Without audio, the length still comes from the instrumental if there is one.
  const lengthOf = async song => song.inst.length
    ? (await new OfflineAudioContext(2, 1, RATE).decodeAudioData(await song.inst[0].arrayBuffer())).duration
    : Number(song.typed) > 0 ? Number(song.typed) : 200; // 200 is the engine's own default
  const addSongs = async songs => {
    const targetId = songs.some(s => s.inst.length || s.voices.length) ? songSprite().id : null;
    const [names, meta, charts, events, durations] =
      ["📊Songs", "📊SongMetadata", "📊SongCharts", "📊SongEvents", "📊SongDurations"].map(list);
    for (const [index, song] of songs.entries()) {
      const original = /^\{([^}]*)\}/.exec(song.meta)?.[1] || song.id;
      // Songs are found by name, so a second difficulty or variation needs its own.
      let name = original;
      if (names.value.includes(name)) name = `${original} (${song.id})`;
      for (let n = 2; names.value.includes(name); n++) name = `${original} (${song.id} ${n})`;
      say(`Adding song ${index + 1} of ${songs.length}…`);
      const id = soundId(name);
      const inst = song.inst.length ? await toMp3(song.inst) : null;
      const voices = song.voices.length ? await toMp3(song.voices) : null;
      if (inst) await addSound(targetId, `Inst_${id}`, inst);
      if (voices) await addSound(targetId, `Voices_${id}`, voices);
      const seconds = inst ? inst.length / RATE : await lengthOf(song);
      push(names, name);
      push(meta, song.meta.replace(/^\{[^}]*\}/, () => `{${name}}`));
      push(charts, song.chart);
      push(events, song.events || BLANK_EVENT);
      push(durations, String(Math.round(seconds * 100) / 100));
      changed();
    }
  };

  const songsManual = () => {
    let chart, metadata, inst, voices = [];
    const [lengthLabel, length] = lengthField();
    const addOne = async () => {
      if (!chart || !metadata) return say("Add the chart and the metadata.");
      const py = await loadPython();
      call(py, "reset");
      await write(py, "chart.json", chart);
      await write(py, "metadata.json", metadata);
      const result = JSON.parse(call(py, "chart_single", chart.name.replace(/(-chart.*)?\.json$/i, "")));
      console.log(result.log);
      if (!result.songs.length) return say("No notes could be converted from that chart.");
      const song = {...result.songs[0], inst: inst ? [inst] : [], voices, typed: length.value};
      await addSongs([song]);
      say("Song added.");
    };
    page("Port songs manually", songsMenu,
      drop("Drop the chart file here, or click", ".json", file => { chart = file; }),
      drop("Drop the metadata file here, or click", ".json", file => { metadata = file; }),
      drop("Optional: drop the instrumental here, or click", "audio/*", file => { inst = file; }),
      drop("Optional: drop the voices here (one or two files), or click", "audio/*", files => { voices = files; }, false, true),
      lengthLabel,
      run("Add song", addOne));
  };

  const readSongs = async (chartFiles, audioFiles) => {
      const py = await loadPython();
      say("Converting charts…");
      call(py, "reset");
      for (const file of chartFiles.filter(f => /\.json$/i.test(f.name))) {
        await write(py, `in/${file.webkitRelativePath}`, file);
      }
      const result = JSON.parse(call(py, "chart_folder"));
      console.log(result.log);
      if (!result.songs.length) return null;

      // songs.py only needs the file names; the real audio stays here until it is compressed.
      const sources = new Map();
      for (const file of [...chartFiles, ...audioFiles].filter(f => /\.(ogg|wav|mp3|flac)$/i.test(f.name))) {
        const path = file.webkitRelativePath;
        const inside = /^(?:.*\/)?((?:gameplay\/)?songs\/.+)$/.exec(path);
        let relative = path.slice(path.indexOf("/") + 1);
        if (!relative.includes("/")) relative = path; // a single song's folder was picked
        const target = inside ? inside[1] : `songs/${relative}`;
        sources.set(`/work/${target}`, file);
        py.FS.mkdirTree(`/work/${target.slice(0, target.lastIndexOf("/"))}`);
        py.FS.writeFile(`/work/${target}`, new Uint8Array());
      }
      const audio = sources.size ? JSON.parse(call(py, "audio_jobs")) : {songs: {}, folders: []};
      return {py, result, sources, audio};
  };

  const songsFolder = () => {
    let chartFiles, audioFiles = [];
    const found = el("div");
    const load = async () => {
      if (!chartFiles) return say("Choose the chart folder first.");
      found.replaceChildren();
      const loaded = await readSongs(chartFiles, audioFiles);
      if (!loaded) return say("No charts found in that folder.");
      const {py, result, sources, audio} = loaded;

      const rows = result.songs.map(song => {
        const id = song.id.toLowerCase();
        const paths = audio.songs[id] || {};
        const row = {song: {...song}};
        const body = el("div");
        for (const [kind, label] of [["inst", "instrumental"], ["voices", "voices"]]) {
          row.song[kind] = (paths[kind] || []).map(p => sources.get(p));
          if (!row.song[kind].length) {
            body.append(drop(`Optional: add the ${label}`, "audio/*", files => { row.song[kind] = [].concat(files); }, false, kind === "voices"));
          }
        }
        if (!audio.folders.some(f => id === f || id.startsWith(`${f}-`))) {
          body.prepend(el("p", {className: "note", textContent: `Missing folder: songs/${song.id}`}));
        }
        if (!row.song.inst.length) {
          const [label, input] = lengthField();
          row.length = input;
          body.append(label);
        }
        const title = /^\{([^}]*)\}/.exec(song.meta)?.[1];
        row.node = el("div", {className: "song"}, el("b", {textContent: `${title} (${song.id})`}), body);
        return row;
      });
      const add = run("Add songs", async () => {
        const songs = rows.map(row => ({...row.song, typed: row.length?.value}));
        await addSongs(songs);
        found.replaceChildren();
        say(`Added ${songs.length} song(s).`);
      });
      found.replaceChildren(...rows.map(row => row.node), add);
      say("");
    };
    page("Port songs from folder", songsMenu,
      drop("1. Click to choose the folder with the chart JSONs", "", files => { chartFiles = files; }, true),
      drop("2. Click to choose the songs audio folder", "", files => { audioFiles = files; }, true),
      run("Load songs", load),
      found);
  };

  // Stages
  const addCostume = async (vm, sprite, name, bytes) => {
    const storage = vm.runtime.storage;
    const asset = storage.createAsset(storage.AssetType.ImageBitmap, storage.DataFormat.PNG, bytes, null, true);
    const size = await createImageBitmap(new Blob([bytes], {type: "image/png"}));
    const old = sprite.getCostumes().findIndex(c => c.name === name);
    await vm.addCostume(`${asset.assetId}.png`, {
      name, asset, assetId: asset.assetId, md5: `${asset.assetId}.png`, dataFormat: "png",
      bitmapResolution: 2, rotationCenterX: size.width / 2, rotationCenterY: size.height / 2
    }, sprite.id);
    if (old !== -1) {
      sprite.deleteCostume(old);
      sprite.renameCostume(sprite.getCostumes().length - 1, name);
    }
  };

  const stageTargets = () => {
    const vm = project();
    const sprite = vm.runtime.targets.find(t => t.isOriginal && !t.isStage && t.getName() === BG_SPRITE);
    if (!sprite) throw new Error(`The project has no "${BG_SPRITE}" sprite.`);
    return {vm, sprite, data: list("🏗️Stagesdata"), camera: list("🏗️OtherStagesData")};
  };
  const exists = (data, stage) => data.value.some(item => String(item).startsWith(`{${stage}}`));

  // For missing images, only a whole missing folder is worth naming.
  const missingNote = (paths, files) => {
    if (!paths.length) return [];
    const have = files.map(f => `/${f.webkitRelativePath.toLowerCase()}`);
    const folders = [...new Set(paths.filter(p => p.includes("/")).map(p => p.slice(0, p.lastIndexOf("/"))))]
      .filter(folder => !have.some(path => path.includes(`/${folder.toLowerCase()}/`)));
    if (!files.length) return ["Missing folder: images"];
    return folders.length ? folders.map(f => `Missing folder: images/${f}`) : ["Some images were missing and left out."];
  };
  const convertStages = async (py, notes = []) => {
    const {vm, sprite, data, camera} = stageTargets();
    say("Converting…");
    const result = JSON.parse(call(py, "convert"));
    const current = sprite.currentCostume;
    for (const image of result.images) {
      await addCostume(vm, sprite, image.replace(/\.png$/, ""), py.FS.readFile(`/work/extractedstages/${image}`));
    }
    sprite.setCostume(current);
    for (const stage of result.stages) {
      if (exists(data, stage.stage)) continue;
      const parts = stage.data.split("|");
      const kept = (parts[5] || "").split(";").filter(entry => result.images.includes(`${entry.split(":")[0]}.png`));
      push(data, [...parts.slice(0, 5), kept.join(";")].join("|"));
      push(camera, stage.camera);
    }
    changed();
    console.log(result.log);
    say([`Added ${result.stages.length} stage(s) and ${result.images.length} costume(s).`, ...notes].join("\n"));
  };

  const portStages = async (stageFiles, imageFiles) => {
        const {data} = stageTargets();
        const py = await loadPython();
        call(py, "reset");
        for (const file of stageFiles.filter(f => /\.(json|hx)$/i.test(f.name))) {
          const path = file.webkitRelativePath;
          // Works with the stages folder itself or a folder that contains one.
          const inside = /(?:^|\/)stages\/(.+)$/.exec(path);
          if (!inside && stageFiles.some(f => /(^|\/)stages\//.test(f.webkitRelativePath))) continue;
          const relative = inside ? inside[1] : path.slice(path.indexOf("/") + 1);
          const stage = relative.split("/")[0].replace(/\.json$/i, "");
          if (!exists(data, stage)) await write(py, `data/stages/${relative}`, file);
        }
        const found = JSON.parse(call(py, "analyze"));
        if (!found.stages.length) return say("No new stages found.");
        const needed = new Set(found.stages.flatMap(s => s.sprites.map(p => p.path.split("/").pop().toLowerCase())));
        const have = new Set();
        for (const file of [...stageFiles, ...imageFiles]) {
          const match = /^(.*)\.(png|xml)$/i.exec(file.name);
          if (match && needed.has(match[1].toLowerCase())) {
            const path = file.webkitRelativePath;
            const relative = path.slice(path.indexOf("/") + 1).replace(/^(shared\/)?images\//, "");
            await write(py, `images/${relative}`, file);
            if (match[2].toLowerCase() === "png") have.add(match[1].toLowerCase());
          }
        }
        const missing = found.stages.flatMap(s => s.sprites)
          .filter(p => !have.has(p.path.split("/").pop().toLowerCase())).map(p => p.path);
        await convertStages(py, missingNote(missing, imageFiles.length ? [...stageFiles, ...imageFiles]
          : stageFiles.filter(f => /\.png$/i.test(f.name))));
  };

  const stagesFolder = () => {
    let stageFiles, imageFiles = [];
    page("Port stages from folder", stagesMenu,
      drop("1. Click to choose the folder with the stage JSONs", "", files => { stageFiles = files; }, true),
      drop("2. Click to choose the images folder", "", files => { imageFiles = files; }, true),
      run("Add stages", async () => {
        if (!stageFiles) return say("Choose the stages folder first.");
        await portStages(stageFiles, imageFiles);
      }));
  };

  // Any picture format the browser can open, re-saved as PNG.
  const toPng = async file => {
    const image = new Image();
    image.src = URL.createObjectURL(file);
    try { await image.decode(); } catch { throw new Error(`${file.name} is not a picture.`); }
    const canvas = el("canvas", {width: image.naturalWidth, height: image.naturalHeight});
    canvas.getContext("2d").drawImage(image, 0, 0);
    URL.revokeObjectURL(image.src);
    return new Promise(resolve => canvas.toBlob(resolve, "image/png"));
  };

  const stagesManual = () => {
    let json, hx, request = 0;
    const needed = el("div");
    const analyze = async () => {
      const mine = ++request;
      needed.replaceChildren();
      if (!json) return;
      try {
        const py = await loadPython();
        const stage = json.name.replace(/\.json$/i, "");
        const load = async () => {
          call(py, "reset");
          await write(py, `data/stages/${stage}/${stage}.json`, json);
          if (hx) await write(py, `data/stages/${stage}/${stage}.hx`, hx);
        };
        await load();
        const found = JSON.parse(call(py, "analyze"));
        if (mine !== request) return;
        if (!found.stages.length) return say("That is not a stage file.");
        if (exists(stageTargets().data, stage)) return say(`A stage named "${stage}" already exists.`);
        const sprites = found.stages[0].sprites;
        const images = new Map(), xmls = new Map();
        needed.append(el("p", {textContent: sprites.length
          ? `Add these costumes to "${BG_SPRITE}". Any file name works; each is renamed for you.`
          : "This stage has no sprites to add."}));
        for (const sprite of sprites) {
          needed.append(drop(`${sprite.name} (original: ${sprite.path})`, "image/*", f => images.set(sprite, f)));
          if (sprite.animated) {
            needed.append(drop(`${sprite.name} XML (animated; without it the image stays still)`, ".xml",
              f => xmls.set(sprite, f)));
          }
        }
        needed.append(run("Add stage", async () => {
          await load();
          for (const sprite of sprites.filter(s => images.has(s))) {
            await write(py, `images/${sprite.path}.png`, await toPng(images.get(sprite)));
            if (xmls.has(sprite)) await write(py, `images/${sprite.path}.xml`, xmls.get(sprite));
          }
          await convertStages(py, images.size < sprites.length ? ["Some images were missing and left out."] : []);
          needed.replaceChildren();
        }));
        say("");
      } catch (error) {
        console.error(error);
        say(`Failed: ${error.message}`);
      }
    };
    page("Port stages manually", stagesMenu,
      drop("Drop the stage JSON here, or click", ".json", file => { json = file; analyze(); }),
      drop("Optional: drop the stage's .hx script", ".hx", file => { hx = file; analyze(); }),
      needed);
  };

  // Characters and noteskins
  const sprite = name => {
    const found = originals().find(t => !t.isStage && t.getName() === name);
    if (!found) throw new Error(`The project has no "${name}" sprite.`);
    return found;
  };
  const nextFrame = () => new Promise(resolve => setTimeout(resolve, 50));
  // Adds PNGs as if uploaded in the editor: small ones are doubled, ones over 960x720 are shrunk.
  const uploadCostumes = async (target, images, half = false) => {
    const vm = project();
    const storage = vm.runtime.storage;
    const current = target.getCostumes()[target.currentCostume]?.name;
    for (const [name, data] of images) {
      let bytes = data;
      let picture = await createImageBitmap(new Blob([bytes], {type: "image/png"}));
      let {width, height} = picture;
      let shrink = Math.min(1, 960 / width, 720 / height);
      const small = width <= 480 && height <= 360;
      // "half" shows the costume at half that size. Small pictures only need resolution 2, so keep every pixel.
      if (half && !small) shrink *= 0.5;
      if (shrink < 1) {
        width = Math.max(1, Math.round(width * shrink));
        height = Math.max(1, Math.round(height * shrink));
        const canvas = el("canvas", {width, height});
        canvas.getContext("2d").drawImage(picture, 0, 0, width, height);
        const blob = await new Promise(resolve => canvas.toBlob(resolve, "image/png"));
        bytes = new Uint8Array(await blob.arrayBuffer());
      }
      const asset = storage.createAsset(storage.AssetType.ImageBitmap, storage.DataFormat.PNG, bytes, null, true);
      const old = target.getCostumes().findIndex(c => c.name === name);
      await vm.addCostume(`${asset.assetId}.png`, {
        name, asset, assetId: asset.assetId, md5: `${asset.assetId}.png`, dataFormat: "png",
        bitmapResolution: small && !half ? 1 : 2,
        rotationCenterX: width / 2, rotationCenterY: height / 2
      }, target.id);
      if (old !== -1) {
        target.deleteCostume(old);
        target.renameCostume(target.getCostumes().length - 1, name);
        target.reorderCostume(target.getCostumes().length - 1, old);
      }
    }
    const index = target.getCostumes().findIndex(c => c.name === current);
    if (index !== -1) target.setCostume(index);
  };

  const characterTargets = () => ({sprite: sprite("Game//Characters"), data: list("🏗️Charactersdata")});
  const convertCharacters = async (py, iconFiles = []) => {
    const targets = characterTargets();
    say("Converting… large characters can take a few minutes, and the page may freeze.");
    await nextFrame();
    const result = JSON.parse(call(py, "convert_characters"));
    console.log(result.log);
    const problems = result.log.split("\n").filter(line => /\[Error\]|\[Warning\] (Could not|No )|^Failed|^ERROR/.test(line.trim()));
    if (!result.characters.length) {
      return say(["No character could be converted.", ...problems.slice(0, 6)].join("\n"));
    }
    let added = 0;
    const incomplete = [];
    for (const [i, character] of result.characters.entries()) {
      say(`Adding ${character.name} (${i + 1} of ${result.characters.length})…`);
      const names = character.costumes.map(file => file.replace(/\.png$/, ""));
      await uploadCostumes(targets.sprite, names.map(n => [n, py.FS.readFile(`/work/extractedcharacters/${n}.png`)]));
      // Which animations have frames. Missing ones are fine: the engine shows its placeholder.
      const complete = character.data.split("|")[3].split(";").every(entry => {
        const costume = entry.split(":")[1];
        return names.some(n => n.startsWith(costume));
      });
      if (!complete) incomplete.push(character.name);
      // Old frames are only dropped when the new port has all of them.
      for (let c = targets.sprite.getCostumes().length - 1; complete && c >= 0; c--) {
        const name = targets.sprite.getCostumes()[c].name;
        if (name.startsWith(`${character.name}#`) && !names.includes(name)) targets.sprite.deleteCostume(c);
      }
      const at = targets.data.value.findIndex(item => String(item).startsWith(`{${character.name}}`));
      if (at === -1) push(targets.data, character.data);
      else {
        targets.data.value = targets.data.value.map((item, n) => n === at ? character.data : item);
        targets.data._monitorUpToDate = false;
      }
      added++;
      changed();
    }
    const note = incomplete.length ? [`Added with missing images: ${incomplete.join(", ")}`] : [];
    const iconNote = await addIcons(py, iconFiles, result.characters.map(c => c.name)).catch(error => {
      console.error(error);
      return `Icons failed: ${error.message}`;
    });
    say([`Added ${added} character(s).`, iconNote, ...note, ...problems.filter(line => !/PNG\/XML|No costume/.test(line)).slice(0, 6)].join("\n"));
  };

  // The asset paths a character JSON uses, each with its animations.
  const readCharacter = async file => {
    let json;
    try { json = JSON.parse((await file.text()).replace(/^\uFEFF/, "")); }
    catch { throw new Error(`${file.name} is not valid JSON.`); }
    if (!Array.isArray(json.animations)) return null;
    const main = json.image || json.assetPath || `characters/${file.name.replace(/\.json$/i, "")}`;
    const assets = new Map();
    for (const anim of json.animations) {
      const path = anim.assetPath || anim.asset || anim.image || main;
      if (!assets.has(path)) assets.set(path, []);
      assets.get(path).push(anim);
    }
    return {json, assets};
  };
  const cleanPath = path => path.split(":").pop().replace(/\\/g, "/").replace(/^\/+/, "");
  // Path below the folder the person picked.
  const inner = file => file.webkitRelativePath.slice(file.webkitRelativePath.indexOf("/") + 1);

  const ICON_SPRITE = "UI//Health/icons";
  const addIcons = async (py, files, characters) => {
    if (!files.length) return "";
    const icons = sprite(ICON_SPRITE);
    // Only the icons folder is wanted, even if a whole images folder was picked.
    const inFolder = files.filter(f => /(^|\/)icons\//i.test(f.webkitRelativePath));
    for (const file of (inFolder.length ? inFolder : files).filter(f => /\.(png|xml)$/i.test(f.name))) {
      await write(py, `images/icons/${file.name}`, file);
    }
    const found = JSON.parse(call(py, "convert_icons")).filter(f => characters.includes(f.replace(/_\d\.png$/, "")));
    await uploadCostumes(icons, found.map(f => [f.slice(0, -4), py.FS.readFile(`/work/extractedicons/${f}`)]), true);
    changed();
    const missing = characters.filter(n => !found.some(f => f.startsWith(`${n}_`)));
    return `Added ${found.length} icon(s).${missing.length ? ` No icon found for: ${missing.join(", ")}` : ""}`;
  };

  const portCharacters = async (dataFiles, imageFiles, songFiles, iconFiles) => {
        characterTargets();
        const py = await loadPython();
        call(py, "reset");
        const wanted = new Set();
        const layout = /(?:^|\/)((?:data|gameplay)\/characters\/.+)$/;
        const hasLayout = dataFiles.some(f => layout.test(f.webkitRelativePath));
        for (const file of dataFiles) {
          const match = layout.exec(file.webkitRelativePath);
          if ((hasLayout && !match) || !/\.(json|xml|png)$/i.test(file.name)) continue;
          await write(py, match ? match[1] : `data/characters/${inner(file)}`, file);
          if (!/\.json$/i.test(file.name) || /^(animation|spritemap\d*)\.json$/i.test(file.name)) continue;
          const character = await readCharacter(file).catch(() => null);
          for (const path of character?.assets.keys() || []) {
            const parts = cleanPath(path).toLowerCase().split("/");
            wanted.add(parts.pop());
            const parent = parts.pop();
            if (parent && !["characters", "images", "shared"].includes(parent)) wanted.add(parent);
          }
        }
        // Only the images these characters use are copied, to save memory.
        for (const file of imageFiles.filter(f => /\.(json|xml|png)$/i.test(f.name))) {
          const parts = file.webkitRelativePath.toLowerCase().split("/");
          parts.push(parts.pop().replace(/\.\w+$/, ""));
          if (!parts.some(part => wanted.has(part))) continue;
          await write(py, `images/${inner(file).replace(/^(.*\/)?images\//, "")}`, file);
        }
        for (const file of songFiles.filter(f => /(-chart|-metadata).*\.json$/i.test(f.name))) {
          await write(py, `data/songs/${inner(file)}`, file);
        }
        await convertCharacters(py, iconFiles);
  };

  const charactersFolder = () => {
    let dataFiles, imageFiles = [], songFiles = [], iconFiles = [];
    page("Port characters from folder", charactersMenu,
      drop("1. Click to choose the folder with the character JSONs", "", f => { dataFiles = f; }, true),
      drop("2. Click to choose the images folder", "", f => { imageFiles = f; }, true),
      drop("3. Choose songs data folder (Optional: It's to make it port only necessary animations and save assets)", "",
        f => { songFiles = f; }, true),
      drop("4. Choose the images/icons folder (Optional)", "", f => { iconFiles = f; }, true),
      run("Add characters", async () => {
        if (!dataFiles) return say("Choose the character folder first.");
        await portCharacters(dataFiles, imageFiles, songFiles, iconFiles);
      }));
  };

  const charactersManual = () => {
    let json, request = 0, iconFiles = [];
    const needed = el("div");
    const read = async file => {
      const mine = ++request;
      json = file;
      needed.replaceChildren();
      try {
        const character = await readCharacter(file);
        if (mine !== request) return;
        if (!character) return say("That is not a character file.");
        const sources = [...character.assets].map(([path, anims]) => {
          const source = {path, anims, atlas: /animateatlas/i.test(anims[0].renderType || character.json.renderType || "")};
          const fields = el("div");
          const show = atlas => {
            source.atlas = atlas;
            source.png = source.xml = source.folder = null;
            sheet.ariaPressed = String(!atlas);
            animate.ariaPressed = String(atlas);
            fields.replaceChildren(...(atlas
              ? [drop("Click to choose the atlas folder (Animation.json and spritemaps)", "", f => { source.folder = f; }, true)]
              : [drop("Drop the spritesheet PNG here, or click", ".png", f => { source.png = f; }),
                drop("Drop the XML here, or click", ".xml", f => { source.xml = f; })]));
          };
          const sheet = button("Spritesheet", () => show(false));
          const animate = button("Atlas animation", () => show(true));
          show(source.atlas);
          source.node = el("div", {className: "song"}, el("b", {textContent: cleanPath(path)}),
            el("div", {className: "toggle"}, sheet, animate), fields);
          return source;
        });
        needed.append(...sources.map(s => s.node), run("Add character", async () => {
          characterTargets();
          const py = await loadPython();
          call(py, "reset");
          const name = json.name.replace(/\.json$/i, "");
          for (const source of sources) {
            const path = `images/${cleanPath(source.path)}`;
            if (!source.atlas) {
              if (source.png) await write(py, `${path}.png`, source.png);
              if (source.xml) await write(py, `${path}.xml`, source.xml);
              for (const anim of source.anims) anim.renderType = "sparrow";
              continue;
            }
            const picked = source.folder || [];
            const roots = picked.filter(f => f.name.toLowerCase() === "animation.json")
              .map(f => f.webkitRelativePath.slice(0, -f.name.length)).sort((a, b) => a.length - b.length);
            for (const file of roots.length ? picked : []) {
              if (file.webkitRelativePath === roots[0] + file.name) await write(py, `${path}/${file.name}`, file);
            }
            for (const anim of source.anims) delete anim.renderType;
          }
          py.FS.mkdirTree("/work/data/characters");
          py.FS.writeFile(`/work/data/characters/${name}.json`, JSON.stringify(character.json));
          await convertCharacters(py, iconFiles);
        }));
        say("");
      } catch (error) {
        console.error(error);
        say(`Failed: ${error.message}`);
      }
    };
    page("Port characters manually", charactersMenu,
      drop("Drop the character JSON here, or click", ".json", read),
      drop("Choose the images/icons folder (Optional)", "", f => { iconFiles = f; }, true),
      needed);
  };

  const SPLASH_SPRITE = "UI//Particles";
  const addSplashes = async (py, files) => {
    await uploadCostumes(sprite(SPLASH_SPRITE),
      files.map(f => [f.slice(0, -4), py.FS.readFile(`/work/extractedsplashes/${f}`)]));
    changed();
  };

  const splashPage = () => {
    let png, xml;
    const name = el("input", {type: "text"});
    page("Port splashes", main,
      drop("Drop the splash spritesheet PNG here, or click", ".png", f => {
        png = f;
        if (!name.value) name.value = f.name.replace(/\.png$/i, "");
      }),
      drop("Drop the XML here, or click", ".xml", f => { xml = f; }),
      el("label", {className: "field"}, "Noteskin splash name (\"default\" replaces the default splashes)", name),
      run("Add splashes", async () => {
        const skin = name.value.trim();
        if (!png || !xml || !skin) return say("Add the spritesheet, the XML and a name.");
        sprite(SPLASH_SPRITE);
        const py = await loadPython();
        await py.loadPackage("numpy");
        call(py, "reset");
        await write(py, "images/splash.png", png);
        await write(py, "images/splash.xml", xml);
        say("Converting…");
        await nextFrame();
        const {files, log} = JSON.parse(call(py, "convert_splash", skin));
        console.log(log);
        if (!files.length) return say("No splash frames could be read from those files.");
        await addSplashes(py, files);
        say(`Added ${files.length} splash costume(s).`);
      }));
  };

  // Numbered receptor frames (_0 to _5) go to the strums; notes, hold pieces and hold ends to the chart.
  const addNoteCostumes = async (images, strums, chart) => {
    const isStrum = ([n]) => /^[1-4]_[0-5](_|$)/.test(n);
    await uploadCostumes(chart, images.filter(i => !isStrum(i)));
    await uploadCostumes(strums, images.filter(isStrum));
  };

  const noteskinPage = () => {
    let png, xml;
    const name = el("input", {type: "text"});
    page("Port noteskins", main,
      drop("Drop the spritesheet PNG here, or click", ".png", f => {
        png = f;
        if (!name.value) name.value = f.name.replace(/\.png$/i, "");
      }),
      drop("Drop the XML here, or click", ".xml", f => { xml = f; }),
      el("label", {className: "field"}, "Noteskin name (\"default\" replaces the default notes)", name),
      run("Add noteskin", async () => {
        const skin = name.value.trim();
        if (!png || !xml || !skin) return say("Add the spritesheet, the XML and a name.");
        const strums = sprite("Notes//StrumNotes"), chart = sprite("Notes//ChartNotes");
        const py = await loadPython();
        await py.loadPackage("numpy");
        call(py, "reset");
        await write(py, "images/noteskin.png", png);
        await write(py, "images/noteskin.xml", xml);
        say("Converting…");
        await nextFrame();
        const {files, log} = JSON.parse(call(py, "convert_noteskin", skin));
        console.log(log);
        if (!files.length) return say("No note frames were recognised in that XML.");
        const suffix = skin === "default" ? "" : `_${skin}`;
        const images = files.map(f => [f.slice(0, -4), py.FS.readFile(`/work/extractednoteskins/${f}`)]);
        say("Adding costumes…");
        await addNoteCostumes(images, strums, chart);
        changed();
        const have = new Set(images.map(([n]) => n.slice(0, n.length - suffix.length)));
        const missing = [1, 2, 3, 4].flatMap(d => ["", "_hold", "_holdend", "_0", "_1", "_2", "_3", "_4", "_5"]
          .map(s => d + s)).filter(n => !have.has(n));
        say([`Added ${images.length} costumes.`, ...(missing.length ? [`Not found in the XML: ${missing.join(", ")}`] : [])].join("\n"));
      }));
  };

  // Weeks
  const WEEK_DATA = /(?:^|\/)((?:data\/(?:weeks|levels)|ui\/story-mode\/levels)\/.+)$/;
  const weekTargets = () => ({menu: sprite("Menu//Menu"), data: list("📰StoryMode")});
  const addWeeks = async py => {
    const {menu, data} = weekTargets();
    const result = JSON.parse(call(py, "convert_weeks"));
    console.log(result.log);
    if (!result.weeks.length) return say("No weeks could be converted.");
    const images = [];
    for (const file of result.images) {
      const bytes = py.FS.readFile(`/work/extractedweeks/${file}`);
      const png = /\.png$/i.test(file) ? bytes : new Uint8Array(await (await toPng(new Blob([bytes]))).arrayBuffer());
      images.push([file.replace(/\.\w+$/, ""), png]);
    }
    await uploadCostumes(menu, images);
    // Each line is its own list item. A week already there is replaced where it is.
    let items = [...data.value];
    for (const week of result.weeks) {
      const start = items.findIndex(item => String(item) === week.lines[0]);
      if (start === -1) { items.push(...week.lines); continue; }
      let end = start + 1;
      while (end < items.length && (!/^\{.*\}$/.test(items[end]) || items[end] === "{hidestorymode}")) end++;
      items.splice(start, end - start, ...week.lines);
    }
    data.value = items;
    data._monitorUpToDate = false;
    changed();
    const missing = result.weeks.filter(w => !images.some(([n]) => n === `week_${w.name}`)).map(w => w.name);
    say([`Added ${result.weeks.length} week(s) and ${images.length} image(s).`,
      ...(missing.length ? [`No image for: ${missing.join(", ")}`] : [])].join("\n"));
  };

  const portWeeks = async (jsonFiles, imageFiles) => {
    weekTargets();
    const py = await loadPython();
    call(py, "reset");
    const wanted = new Set();
    for (const file of jsonFiles.filter(f => /\.(json|png|jpe?g)$/i.test(f.name))) {
      const match = WEEK_DATA.exec(file.webkitRelativePath);
      await write(py, match ? match[1] : `data/weeks/${inner(file)}`, file);
      if (!/\.json$/i.test(file.name)) continue;
      const stem = file.name.slice(0, -5).toLowerCase();
      for (const name of [stem, `week${stem}`, `week_${stem}`]) wanted.add(name);
      const asset = /"titleAsset"\s*:\s*"([^"]+)"/.exec(await file.text())?.[1];
      if (asset) wanted.add(cleanPath(asset).split("/").pop().toLowerCase());
    }
    for (const file of imageFiles.filter(f => /\.(png|jpe?g)$/i.test(f.name))) {
      if (!/storymenu/i.test(file.webkitRelativePath) && !wanted.has(file.name.replace(/\.\w+$/, "").toLowerCase())) continue;
      const match = /(?:^|\/)((?:shared\/)?images\/.+)$/.exec(file.webkitRelativePath);
      await write(py, match ? match[1] : `images/${inner(file)}`, file);
    }
    await addWeeks(py);
  };

  const weeksFolder = () => {
    let jsonFiles, imageFiles = [];
    page("Port weeks from folder", weeksMenu,
      drop("1. Click to choose the folder with the week JSONs", "", f => { jsonFiles = f; }, true),
      drop("2. Click to choose the images folder", "", f => { imageFiles = f; }, true),
      run("Add weeks", async () => {
        if (!jsonFiles) return say("Choose the weeks folder first.");
        await portWeeks(jsonFiles, imageFiles);
      }));
  };

  const weeksManual = () => {
    let json, image;
    page("Port weeks manually", weeksMenu,
      drop("Drop the week JSON here, or click", ".json", f => { json = f; }),
      drop("Drop the week image here, or click", "image/*", f => { image = f; }),
      run("Add week", async () => {
        if (!json) return say("Add the week JSON.");
        weekTargets();
        const py = await loadPython();
        call(py, "reset");
        const name = json.name.replace(/\.json$/i, "");
        await write(py, `data/weeks/${json.name}`, json);
        // Renamed to what the converter looks for, whatever the JSON calls its title image.
        if (image) {
          const asset = /"titleAsset"\s*:\s*"([^"]+)"/.exec(await json.text())?.[1];
          await write(py, `images/${asset ? cleanPath(asset) : name}.png`, await toPng(image));
        }
        await addWeeks(py);
      }));
  };

  // Modcharts
  // Resolves with the position of the chosen song, or null if the window is closed.
  const chooseSong = songs => new Promise(resolve => {
    const box = el("dialog", {id: "port-ask"});
    const buttons = songs.map((song, i) => button(`${i + 1}. ${song}`, () => box.close(String(i))));
    box.append(el("p", {textContent: "Which song is this modchart for?"}),
      el("div", {className: "songs"}, ...buttons),
      el("div", {className: "actions"}, button("Cancel", () => box.close(""))));
    box.addEventListener("close", () => {
      box.remove();
      resolve(box.returnValue === "" ? null : Number(box.returnValue));
    });
    document.body.appendChild(box);
    box.showModal();
  });

  const modchartPage = () => {
    let file;
    page("Port modcharts", main,
      drop("Drop the modchart here, or click (.lua, .hx or .xml)", ".lua,.hx,.xml", f => { file = f; }),
      run("Add modchart", async () => {
        if (!file) return say("Choose the modchart first.");
        const data = list("🎼Modcharts");
        const songs = [...list("📊Songs").value];
        if (!songs.length) return say("There are no songs yet. Add the song first.");
        const at = await chooseSong(songs);
        if (at === null) return say("");
        // The song's metadata sits at the same position: {name}: {bpm}: ...
        const meta = String(list("📊SongMetadata").value[at] || "");
        const tempo = Number([...meta.matchAll(/\{([^}]*)\}/g)][1]?.[1]) || 0;
        const py = await loadPython();
        // Lua support is not part of Pyodide, so a build of it sits next to the converters.
        await py.loadPackage(new URL("converters/lupa-2.2-2-cp312-cp312-pyodide_2024_0_wasm32.whl", location.href).href);
        call(py, "reset");
        await write(py, file.name, file);
        say("Converting…");
        await nextFrame();
        const {text, log, chosen} = JSON.parse(call(py, "convert_modchart", tempo || 0));
        console.log(log);
        if (!text) return say(log.trim() || "No events were found in that modchart.");
        // Same position as the song, with blank items for any songs before it that have no modchart.
        const items = [...data.value];
        while (items.length < at) items.push("");
        const replaced = Boolean(items[at]);
        items[at] = text;
        data.value = items;
        data._monitorUpToDate = false;
        changed();
        const notes = log.split("\n").filter(line => line.includes("warning:")).map(line => line.trim());
        say([`${replaced ? "Replaced" : "Added"} the modchart for ${songs[at]} (item ${at + 1}).`,
          ...(tempo > 0 ? [] : ["No BPM in this song's metadata, so 150 was used."]),
          ...chosen.map(c => `Used the first option for ${c}`), ...notes].join("\n"));
      }));
  };

  // Entire mod
  // The same as the engine's "Delete all of the pre-packaged things" block. Numbers are how many items stay.
  const PACKAGED_LISTS = {"🏗️Charactersdata": 3, "🏗️OtherStagesData": 1, "🏗️Stagesdata": 1, "📊SongCharts": 0,
    "📊SongEvents": 0, "📊SongMetadata": 0, "📊SongDurations": 0, "📊Songs": 0, "📰StoryMode": 0, "🗨️Dial": 0, "🎼Modcharts": 0};
  // Costume numbers to delete, as shown in the editor (first to last, the later range first).
  const PACKAGED_COSTUMES = {"Game//Characters": [[62, Infinity], [28, 41]], "Game//Background": [[9, Infinity]],
    "UI//Health/icons": [[19, Infinity]], "Menu//Menu": [[41, Infinity]]};
  const PIXEL_SPRITES = ["Notes//StrumNotes", "Notes//ChartNotes", "UI//Particles", "UI//Countdown", "UI//Judgments"];

  const wipePackaged = () => {
    // Everything is looked up before anything is deleted, so a wrong name changes nothing.
    const lists = Object.entries(PACKAGED_LISTS).map(([name, keep]) => [list(name), keep]);
    const costumes = Object.entries(PACKAGED_COSTUMES).map(([name, ranges]) => [sprite(name), ranges]);
    const player = sprite("Game//SongPlayer");
    for (const [data, keep] of lists) {
      data.value = data.value.slice(0, keep);
      data._monitorUpToDate = false;
    }
    for (const [target, ranges] of costumes) {
      for (const [first, last] of ranges) {
        for (let i = Math.min(last, target.getCostumes().length); i >= first; i--) target.deleteCostume(i - 1);
      }
    }
    for (let i = player.getSounds().length - 1; i >= 0; i--) player.deleteSound(i);
    changed();
  };
  const wipePixel = () => {
    for (const target of PIXEL_SPRITES.map(sprite)) {
      for (let i = target.getCostumes().length - 1; i >= 0; i--) {
        if (target.getCostumes()[i].name.includes("_pixel")) target.deleteCostume(i);
      }
    }
    changed();
  };

  const portReplacements = async files => {
    const py = await loadPython();
    call(py, "reset");
    const audio = new Map();
    for (const file of files) {
      // The script expects these capitals, and the browser's file system cares.
      const path = inner(file).replace(/^((?:shared\/)?images\/)ui\/game\/(hud\/)?/i,
        (all, images, hud) => `${images}UI/game/${hud ? "HUD/" : ""}`);
      if (/\.(ogg|wav|mp3)$/i.test(path)) {
        audio.set(path, file);
        await write(py, path, new Blob([]));
      } else if (/(^|\/)images\/(UI\/.*|[^\/]+)\.(png|jpe?g|xml)$/i.test(path)) {
        await write(py, path, file);
      }
    }
    const {assets, log} = JSON.parse(call(py, "convert_replace"));
    console.log(log);
    let count = 0;
    const problems = [];
    for (const asset of assets) {
      say(`Replacing ${asset.name}…`);
      try {
        let data;
        if (asset.sources) data = await toMp3(asset.sources.map(path => audio.get(path)));
        else {
          data = py.FS.readFile(`/work/extractedreplace/${asset.file}`);
          if (!/\.png$/i.test(asset.file)) data = new Uint8Array(await (await toPng(new Blob([data]))).arrayBuffer());
        }
        for (const name of asset.sprites) {
          const target = sprite(name);
          if (asset.sources) {
            const old = target.getSounds().findIndex(s => s.name === asset.name);
            await addSound(target.id, asset.name, data);
            if (old !== -1) target.reorderSound(target.getSounds().length - 1, old);
          } else await uploadCostumes(target, [[asset.name, data]]);
          count++;
        }
      } catch (error) {
        console.error(asset.name, error);
        problems.push(`${asset.name}: ${error.message}`);
      }
    }
    changed();
    say([`Replaced or added ${count} asset(s).`, ...problems.slice(0, 5)].join("\n"));
  };

  const portModNoteskins = async files => {
    const strums = sprite("Notes//StrumNotes"), chart = sprite("Notes//ChartNotes");
    const py = await loadPython();
    await py.loadPackage("numpy");
    call(py, "reset");
    for (const file of files.filter(f => /\.(json|xml|png)$/i.test(f.name))) await write(py, inner(file), file);
    const {files: made, splashes, log} = JSON.parse(call(py, "convert_mod_noteskins"));
    console.log(log);
    const images = made.map(f => [f.slice(0, -4), py.FS.readFile(`/work/extractednoteskins/${f}`)]);
    await addNoteCostumes(images, strums, chart);
    changed();
    if (splashes.length) await addSplashes(py, splashes);
    say(`Added ${images.length} note costume(s) and ${splashes.length} splash costume(s).`);
  };

  // A yes/no window inside the page. Escape counts as No.
  const ask = question => new Promise(resolve => {
    const box = el("dialog", {id: "port-ask"});
    const answer = value => () => box.close(value);
    box.append(el("p", {textContent: question}),
      el("div", {className: "actions"}, button("No", answer("no")), button("Yes", answer("yes"))));
    box.addEventListener("close", () => {
      box.remove();
      resolve(box.returnValue === "yes");
    });
    document.body.appendChild(box);
    box.showModal();
  });

  // Kept as Stage variables, so they are saved inside the project and travel with an export.
  const WIPED = "⚙️PortWipedPackaged";
  const PIXEL_WIPED = "⚙️PortWipedPixel";
  const stage = () => originals().find(t => t.isStage);
  const isDone = name => Object.values(stage().variables).some(v => v.name === name && String(v.value) === "true");
  const markDone = name => {
    stage().lookupOrCreateVariable(name, name).value = "true";
    changed();
  };

  // The mod's icon on the left and its name on the right.
  let iconUrl;
  const showModInfo = async (card, files) => {
    const find = name => files.find(f => inner(f).toLowerCase() === name);
    const icon = find("_polymod_icon.png");
    const meta = find("_polymod_meta.json");
    let title = "";
    try { title = JSON.parse((await meta.text()).replace(/^\uFEFF/, "")).title; } catch {}
    if (iconUrl) URL.revokeObjectURL(iconUrl);
    iconUrl = icon && URL.createObjectURL(icon);
    card.replaceChildren(...(icon ? [el("img", {src: iconUrl, alt: ""})] : []),
      el("b", {textContent: title || files[0]?.webkitRelativePath.split("/")[0] || ""}));
  };

  const entireMod = () => {
    let files;
    const card = el("div", {className: "mod-info"});
    page("Port entire mod", main,
      drop("Click to choose the mod folder", "", f => { files = f; showModInfo(card, f); }, true),
      card,
      run("Port mod", async () => {
        if (!files) return say("Choose the mod folder first.");
        // Never asked again once done: a second wipe would delete the wrong costumes.
        if (!isDone(WIPED) && await ask("Wipe unnecessary prepackaged things? (Songs, Characters, Stages, etc)")) {
          wipePackaged();
          markDone(WIPED);
        }
        if (!isDone(PIXEL_WIPED) && await ask("Also delete the pixel noteskin and pixel UI?")) {
          wipePixel();
          markDone(PIXEL_WIPED);
        }
        const under = pattern => files.filter(f => pattern.test(`/${inner(f)}`));
        const images = under(/^\/(shared\/)?images\//i);
        const report = [];
        const step = async (label, found, task) => {
          if (!found.length) return report.push(`${label}: none found.`);
          try {
            await task();
            report.push(`${label}: ${status.textContent}`);
          } catch (error) {
            console.error(error);
            report.push(`${label} failed: ${error.message}`);
          }
        };
        const charts = under(/\/songs\/.*\.json$/i);
        await step("Songs", charts, async () => {
          const loaded = await readSongs(charts, under(/\/songs\/.*\.(ogg|wav|mp3|flac)$/i));
          if (!loaded) return say("No charts could be converted.");
          const {result, sources, audio} = loaded;
          const songs = result.songs.map(song => {
            const paths = audio.songs[song.id.toLowerCase()] || {};
            return {...song, inst: (paths.inst || []).map(p => sources.get(p)),
              voices: (paths.voices || []).map(p => sources.get(p))};
          });
          await addSongs(songs);
          say(`Added ${songs.length} song(s).`);
        });
        const stages = under(/\/(data|gameplay)\/stages\//i);
        await step("Stages", stages, () => portStages(stages, images));
        const characters = under(/\/(data|gameplay)\/characters\//i);
        await step("Characters", characters, () => portCharacters(characters, images,
          under(/\/songs\/.*\.json$/i), under(/\/icons\//i)));
        const weeks = under(WEEK_DATA);
        await step("Weeks", weeks, () => portWeeks(weeks, images));
        const skins = under(/^\/data\/(noteskins|notestyles)\/.*\.json$/i);
        await step("Noteskins", skins, () => portModNoteskins([...skins, ...images, ...under(/^\/(shared\/ui|default\/ui)\//i)]));
        const extras = under(/^\/(shared\/)?(images|sounds|music)\//i);
        await step("Replaced assets", extras, () => portReplacements(extras));
        say(report.join("\n"));
      }));
  };

  // Menus
  const weeksMenu = () => page("Port weeks", main,
    choices(button("From folder", weeksFolder), button("Manually", weeksManual)));
  const choices = (...buttons) => el("div", {className: "choices"}, ...buttons);
  const songsMenu = () => page("Port songs", main,
    choices(button("From folder", songsFolder), button("Manually", songsManual)));
  const stagesMenu = () => page("Port stages", main,
    choices(button("From folder", stagesFolder), button("Manually", stagesManual)));
  const charactersMenu = () => page("Port characters", main,
    choices(button("From folder", charactersFolder), button("Manually", charactersManual)));
  const main = () => page("Port (For now only Vslice)", null, choices(
    button("Songs", songsMenu),
    button("Stages", stagesMenu),
    button("Characters", charactersMenu),
    button("Noteskin", noteskinPage),
    button("Splashes", splashPage),
    button("Modcharts", modchartPage),
    button("Weeks", weeksMenu),
    button("Entire mod", entireMod)));

  // While the window is open, keep dropped files away from TurboWarp and the browser.
  for (const type of ["dragenter", "dragover", "drop"]) {
    dialog.addEventListener(type, event => {
      event.preventDefault();
      event.stopPropagation();
      if (type === "dragover") event.target.closest(".drop")?.classList.add("over");
    });
  }

  window.openPortWindow = () => {
    main();
    dialog.showModal();
  };
})();

#!/usr/bin/env python3
"""FNF modchart (Lua / HX / HXC / Codename XML) -> Scratch engine converter.

Put this file in the folder with your modcharts and run:
    pip install lupa
    python convert_modcharts.py
Output goes to ./convertedmodcharts/<name>.txt

The script asks for the BPM of each chart; press Enter to use 150.
"""
import math
import random
import re
import sys
import traceback
import xml.etree.ElementTree as ET
from pathlib import Path

DEFAULT_BPM = 150.0
STRUM_X = [92, 204, 316, 428, 732, 844, 956, 1068]   # 720p default strum positions
STRUM_Y = 50

# ---------------------------------------------------------------- helpers

def num(v, default=0.0):
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    try:
        f = float(v)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default

def fmt(v):
    s = f"{v:.3f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s

def clamp(v, lo, hi):
    return max(lo, min(hi, v))

def ease_name(e):
    """cubeOut / outCubic / quadInOut ... -> engine spelling."""
    s = str(e or "linear").lower().replace("flxease.", "")
    kinds = {"quad": "Quad", "cube": "Cubic", "cubic": "Cubic", "quart": "Quart",
             "quint": "Quint", "sine": "Sine", "expo": "Expo", "circ": "Circ",
             "back": "Back", "elastic": "Elastic", "bounce": "Bounce",
             "smoothstep": "Sine", "smootherstep": "Sine"}
    kind = next((v for k, v in kinds.items() if k in s), None)
    if not kind:
        return "linear"
    if "inout" in s or "outin" in s or "smooth" in s:
        return "inOut" + kind
    rest = s.replace("sine", "s")          # "sine" contains "in"
    return ("out" if "out" in rest else "in") + kind

# ---------------------------------------------------------------- timeline

class Timeline:
    """Collects events. Handles layered values (global + side + column)."""

    def __init__(self):
        self.events = []          # [beat, len, ease, mod, value, player]
        self.layers = {}          # (mod, player) -> {layer: value}
        self.state = {}           # (mod, player) -> last value sent

    def raw(self, beat, length, ease, mod, value, player=0):
        value = value if isinstance(value, str) else fmt(value)
        self.events.append([round(max(beat, 0), 3), round(max(length, 0), 3),
                            ease if length > 0 else "linear", mod, value, player])

    def trigger(self, beat, mod, value="1"):
        self.raw(beat, 0, "linear", mod, value, 0)

    def event(self, beat, name, *values):
        parts = [name] + [v for v in values if v not in (None, "")]
        text = ",".join(re.sub(r"\s+", "_", str(p)).replace(";", "").replace(",", "_")
                        for p in parts)
        self.trigger(beat, "event", text)

    def set(self, beat, length, ease, mod, value, player=0, start=None,
            layer="base", how="add", default=0.0):
        """Tween one layer of a mod; the sent value combines all layers."""
        players = (1, 2) if player == 0 and self.is_split(mod) else (player,)
        for p in players:
            layers = self.layers.setdefault((mod, p), {})

            def total(v):
                vals = dict(layers)
                if p:
                    vals.update({"0:" + k: x for k, x in self.layers.get((mod, 0), {}).items()})
                vals[layer] = v
                if how == "mul":
                    return math.prod(vals.values())
                return default + sum(x - default for x in vals.values())

            key = (mod, p)
            previous = self.state.get(key, self.state.get((mod, 0), default))
            if start is not None:
                s = total(start)
                if abs(s - previous) > 1e-3:
                    self.raw(beat, 0, "linear", mod, s, p)
                    previous = s
            end = total(value)
            layers[layer] = value
            if abs(end - previous) > 1e-3:
                self.raw(beat, length, ease, mod, end, p)
            self.state[key] = end
            if p == 0:
                self.state.pop((mod, 1), None)
                self.state.pop((mod, 2), None)

    def is_split(self, mod):
        return any((mod, p) in self.layers for p in (1, 2))

    def reset(self, beat, player=0):
        self.raw(beat, 0, "linear", "reset", "0", player)
        for d in (self.layers, self.state):
            for key in [k for k in d if player in (0, k[1])]:
                if not re.match(r"cam|hud|bw|scan|vign|color|pixel|black|health", key[0]):
                    del d[key]

    # ---- output: dedupe, merge p1+p2, merge beats, compress ranges
    def render(self):
        seen = {}
        for i, e in enumerate(self.events):
            beat, length, ease, mod, value, player = e
            unique = (beat, mod, player, length > 0)
            if mod in ("event", "beatzoom"):
                unique += (value, i)
            seen[unique] = e
        events = list(seen.values())
        sides = {}
        for e in events:
            if e[5]:
                sides.setdefault(tuple(e[:5]), set()).add(e[5])
        merged, done = [], set()
        for e in events:
            key = tuple(e[:5])
            if e[5] and sides[key] == {1, 2}:
                if key in done:
                    continue
                done.add(key)
                e = list(key) + [0]
            merged.append(e)
        groups = {}
        for i, (beat, length, ease, mod, value, player) in enumerate(merged):
            # "event" lines stay separate per beat so file order is preserved
            key = (length, ease, mod, value, player, i if mod == "event" else 0)
            groups.setdefault(key, []).append(beat)

        def order(item):
            key, beats = item
            length, mod = key[0], key[2]
            return (0 if mod == "reset" else 1 if length == 0 else 2, min(beats))

        out = []
        for (length, ease, mod, value, player, _), beats in sorted(groups.items(), key=order):
            out.append(f"{compress(beats)} {fmt(length)} {ease} {mod} {value} {player}")
        return ";".join(out)

def compress(beats):
    b = sorted(set(beats))
    parts, i = [], 0
    while i < len(b):
        j = i + 1
        if j < len(b):
            step = b[j] - b[i]
            while j + 1 < len(b) and abs((b[j + 1] - b[j]) - step) < 1e-4:
                j += 1
            if j - i >= 2:
                tail = "" if abs(step - 1) < 1e-4 else ":" + fmt(step)
                parts.append(f"{fmt(b[i])}:{fmt(b[j])}{tail}")
                i = j + 1
                continue
        parts.append(fmt(b[i]))
        i += 1
    return ",".join(parts)

# ---------------------------------------------------------------- shaders

class Shaders:
    """Turns source shader values into engine effects / camera moves."""

    def __init__(self, tl):
        self.tl = tl
        self.kind = {}            # shader name -> shader type
        self.values = {}

    def set(self, beat, length, ease, name, prop, value, start=None):
        kind = (str(name) + " " + self.kind.get(str(name), "")).lower()
        prop = str(prop).lower()
        value = num(value)
        key = (str(name).lower(), prop)
        old = self.values.get(key)
        self.values[key] = value
        if start is None:
            start = old if old is not None else (1.0 if prop == "zoom" else 0.0)
        start = num(start)

        def instant(mod, v):
            self.tl.set(beat, 0, "linear", mod, v)

        def held(scale=1.0, cap=None):      # shader effects cannot tween
            v = start if length > 0 and value != 0 and start != 0 else value
            if length > 0 and value == 0:
                v = start
                after = True
            else:
                after = False
            v *= scale
            v = v if cap is None else clamp(v, -cap, cap)
            return v, after

        def effect(mod, scale=1.0, cap=None):
            v, after = held(scale, cap)
            instant(mod, v)
            if after:                       # switch off when the source tween ends
                self.tl.raw(beat + length, 0, "linear", mod, 0)
                self.tl.state[(mod, 0)] = 0

        if re.search(r"gr[ea]y", kind) and prop == "strength":
            effect("bw", 1, 1)
        elif "scanline" in kind or "speedline" in kind:
            effect("scanline", 1, 1)
        elif "vignette" in kind and prop in ("strength", "amount"):
            effect("vignette", 1, 100)
        elif re.search(r"pixel|mosaic", kind):
            effect("pixel")
        elif "bars" in kind and prop == "effect":
            effect("blackbars")
        elif "color" in kind and prop in ("hue", "hueshift"):
            effect("color", 200)
        elif re.search(r"mirror|fisheye|barrel", kind):
            if prop == "zoom":
                cam = lambda z: clamp((1 / max(abs(z), 0.2) - 1) * 100, -35, 45)
                self.tl.set(beat, length, ease, "camz", 100 + cam(value),
                            start=100 + cam(start) if length else None,
                            layer="mirror", default=100)
            elif prop == "angle":
                cam = lambda a: clamp(((a + 180) % 360 - 180) * 0.2, -12, 12)
                for mod, k in (("camr", 1.0), ("hudr", 0.5)):
                    self.tl.set(beat, length, ease, mod, cam(value) * k,
                                start=cam(start) * k if length else None, layer="mirror")
        elif "shake" in kind and prop == "strength" and max(value, start) > 0:
            self.tl.trigger(beat, "screenshake")

# ---------------------------------------------------------------- Lua

PRELUDE = r"""
os, io, require, package, dofile, loadfile, python = nil,nil,nil,nil,nil,nil,nil
load, loadstring = nil, nil
math.pow = math.pow or function(a,b) return a^b end
math.atan2 = math.atan2 or math.atan
unpack = unpack or table.unpack
table.getn = table.getn or function(t) return #t end
function __guard(f, ...)
  local sethook = debug and debug.sethook
  if sethook then sethook(function() error("script loop limit") end, "", 50000000) end
  local ok, err = pcall(f, ...)
  if sethook then sethook() end
  return ok, err
end
"""

def lua_runtime():
    for mod in ("lupa.luajit21", "lupa.lua51", "lupa"):
        try:
            m = __import__(mod, fromlist=["LuaRuntime"])
        except ImportError:
            continue
        return m.LuaRuntime(unpack_returned_tuples=True, register_eval=False,
                            register_builtins=False,
                            attribute_filter=lambda *a: (_ for _ in ()).throw(AttributeError()))
    sys.exit("Lua support missing. Run:  pip install lupa")

class LuaChart:
    PROXY = re.compile(r"(global|player|opponent|drunk|tipsy|angle|playerAngle|opponentAngle|"
                       r"playerRot|opponentRot|note\d|note2\d|angle\d|reverse\d|playerStrums\d)$")

    def __init__(self, source, bpm):
        self.bpm = bpm
        self.tl = Timeline()
        self.shaders = Shaders(self.tl)
        self.beat = 0.0
        self.props = {}
        self.sprites = {}                 # tag -> {"hud": bool}
        self.timers = []
        self.warnings = []
        self.sampling = False             # Kade per-frame mode
        self.sampling_psych = False       # Psych onUpdate movement
        self.live, self.tweens = {}, {}
        self.held = None                  # properties written on in-between frames
        self.sent = {}                    # last per-frame value put on the timeline
        self.random = random.Random(1)
        self.base_zoom = None
        self.sway = bool(re.search(r"math\.sin\(\(currentBeat \+ i\*0\.25\)", source))
        self.lua = lua_runtime()
        self.g = self.lua.globals()
        self.lua.execute(PRELUDE)
        self.source = source

    # ---- unit conversion
    def beats(self, seconds):
        return num(seconds) * self.bpm / 60.0

    # ---- central property write
    def write(self, obj, prop, value, seconds=0, ease="linear"):
        obj, prop = str(obj), str(prop)
        length, ease = self.beats(seconds), ease_name(ease)
        old = self.props.get((obj, prop))
        if self.held is not None and self.sampling_psych == "between":
            self.held.add((obj, prop))       # remember it, but emit nothing yet
            self.sent.setdefault((obj, prop), num(self.read(obj, prop)))
            self.props[(obj, prop)] = value
            self.live.pop((obj, prop), None)
            return old
        start = num(self.read(obj, prop))
        self.props[(obj, prop)] = value
        v = num(value)
        self.live.pop((obj, prop), None)
        if length > 0:
            self.live[(obj, prop)] = (start, v, self.beat, length)
        elif self.sampling_psych and abs(v - self.sent.get((obj, prop), start)) < 300:
            length, ease = 0.25, "linear"        # per-frame movement, blended between samples
        if self.sampling_psych:                  # bigger jumps (screen wraps) stay instant
            self.sent[(obj, prop)] = v
            if self.held is not None:
                self.held.discard((obj, prop))
        else:
            self.sent.pop((obj, prop), None)
        tl, b = self.tl, self.beat
        full = obj + "." + prop

        def put(mod, val, player=0, **kw):
            tl.set(b, length, ease, mod, val, player, **kw)

        m = re.match(r"strum(\d)$", obj)
        if m:
            i = int(m[1])
            col, side = i % 4, 1 if i < 4 else 2
            if prop == "x" and not (self.sway and self.sampling):
                put(f"movex{col}", (v - STRUM_X[i]) / 2, side)
            elif prop == "y":
                put(f"movey{col}", -(v - STRUM_Y) / 2, side)
            elif prop == "angle":
                put(f"confusion{col}", v, side)
            elif prop == "alpha":
                put(f"alpha{col}", clamp(v, 0, 1), side, default=1)
            elif prop == "direction":
                put(f"path{col}", v - 90, side)
            elif prop in ("scale.x", "scale.y"):
                put(f"scale{prop[-1]}{col}", v / 0.7, side, default=1)
            elif prop == "downScroll":
                put(f"reverse{col}", v, side)
        elif self.PROXY.match(obj):
            self.proxy(obj, prop, v, put)
        elif full == "defaultCamZoom" or full == "camGame.zoom":
            self.base_zoom = self.base_zoom or (v if full == "defaultCamZoom" else 1.0)
            put("camz", v / (self.base_zoom or 1) * 100, default=100, layer="base")
        elif obj in ("camHUD", "strumCam", "notesCam"):
            if prop == "zoom":
                put("hudz", v * 100, default=100)
            elif prop == "angle":
                put("hudr", v)
            elif prop == "alpha":
                put("hudopacity", (1 - clamp(v, 0, 1)) * 100)
            elif prop == "x":
                put("hudx", -v / 2)
            elif prop == "y":
                put("hudy", v / 2)
        elif obj == "camGame" and prop == "angle":
            put("camr", v)
        elif prop == "alpha" and self.sprites.get(obj, {}).get("hud") and re.search("black|dark", obj, re.I):
            put("blackfade", clamp(v, 0, 1) * 100)
        elif prop == "alpha" and obj.startswith("healthBar"):
            put("healthbaropacity", (1 - clamp(v, 0, 1)) * 100)
        return old

    def proxy(self, obj, prop, v, put):
        m = re.match(r"(.*?)(\d?)$", obj)
        name, index = m[1], m[2]
        if obj.startswith("note2") and len(obj) > 5:
            name, index = "note2", obj[5:]
        col = int(index) % 4 if index else None
        side = (1 if int(index) < 4 else 2) if index else 0
        who = 1 if obj.startswith("opponent") else 2 if obj.startswith("player") else 0
        if name in ("global", "player", "opponent"):
            mod = {"x": "movex", "y": "movey"}.get(prop)
            if who:                       # per-side offsets use the "a" variants
                mod = mod and "a" + mod
            if mod:
                put(mod, v / 2 if prop == "x" else -v / 2, who)
            elif prop == "angle":
                put("transformz", clamp(-v / 1000, -1, 3), who)
            elif prop == "alpha":
                put("alpha", clamp(v, 0, 1), who, default=1, how="mul")
        elif name in ("note", "note2"):
            if prop == "x":
                put(f"movex{col}", v / 2, side, layer=name)
            elif prop == "y":
                put(f"movey{col}", -v / 2, side, layer=name)
            elif prop == "angle":
                put(f"transform{col}z", clamp(-v / 1000, -1, 3), side, layer=name)
            elif prop == "alpha":
                put(f"alpha{col}", clamp(v, 0, 1), side, default=1, how="mul", layer=name)
        elif name == "playerStrums":      # offset sprites used by some charts
            if prop == "x":
                put(f"movex{col}", v / 2, side, layer="ps")
            elif prop == "y":
                put(f"movey{col}", -v / 2, side, layer="ps")
        elif name == "reverse" and prop == "y":
            put(f"reverse{col}", v, side)
        elif name == "angle" and prop == "angle":
            put(f"confusion{col}" if index else "confusion", v, side, layer="angle")
        elif name in ("playerAngle", "opponentAngle") and prop == "angle":
            put("confusion", v, who, layer="sideangle")
        elif name in ("drunk", "tipsy") and prop in ("x", "y"):
            put("drunk" if name == "drunk" else "tipsy", v, layer=prop)
        elif name in ("playerRot", "opponentRot"):
            if prop == "x":
                put("centerrotatez", math.radians(v), who)
            elif prop == "y":
                put("centerrotatey", math.radians(v + 90), who)

    def read(self, obj, prop):
        obj, prop = str(obj), str(prop)
        if (obj, prop) in self.live:
            a, b, t0, length = self.live[(obj, prop)]
            if self.beat < t0 + length - 1e-6:
                return a + (b - a) * max(0, self.beat - t0) / length
        if (obj, prop) in self.props:
            return self.props[(obj, prop)]
        m = re.match(r"strum(\d)$", obj)
        if m:
            return {"x": STRUM_X[int(m[1])], "y": STRUM_Y, "alpha": 1, "direction": 90,
                    "scale.x": 0.7, "scale.y": 0.7}.get(prop, 0)
        if prop in ("alpha", "scale.x", "scale.y", "zoom"):
            return 1
        return {"defaultCamZoom": 0.9, "songSpeed": 2.5}.get(obj, 0)

    def start_tween(self, tag, path, values, seconds=1, options=None, *a):
        tag, path = str(tag), str(path)
        member = re.match(r"(strumLineNotes|playerStrums|opponentStrums)\.members\[(-?\d+)\](\.scale)?$", path)
        if member:
            if not 0 <= int(member[2]) < 8:
                return
            obj = f"strum{(int(member[2]) + (4 if member[1] == 'playerStrums' else 0)) % 8}"
            prefix = "scale." if member[3] else ""
        else:
            obj, _, prefix = path.partition(".")
            prefix = prefix + "." if prefix else ""
        opt = dict(options.items()) if options is not None else {}
        ease, seconds = str(opt.get("ease") or "linear"), num(seconds)
        keys = [(obj, prefix + str(k), num(self.read(obj, prefix + str(k))), num(v))
                for k, v in (values.items() if values is not None else [])]
        for o, prop, _, end in keys:
            self.write(o, prop, end, seconds, ease)
        repeat = str(opt.get("type", "")).upper()
        self.tweens[tag] = {"keys": keys, "seconds": seconds, "ease": ease, "back": True,
                            "repeat": repeat if repeat in ("PINGPONG", "LOOPING") else "",
                            "next": self.beat + self.beats(seconds)}

    def repeat_tween(self, tag):
        t = self.tweens[tag]
        ease = t["ease"]
        for obj, prop, start, end in t["keys"]:
            if t["repeat"] == "LOOPING":
                self.write(obj, prop, start)
                self.write(obj, prop, end, t["seconds"], ease)
            else:                                    # played backwards: mirror the ease
                back = ease_name(ease)
                if not back.startswith("inOut"):
                    back = re.sub("^(in|out)", lambda m: "out" if m[1] == "in" else "in", back)
                self.write(obj, prop, start if t["back"] else end, t["seconds"], back if t["back"] else ease)
        t["back"] = not t["back"]
        t["next"] += self.beats(t["seconds"])

    def cancel_tween(self, tag, *a):
        t = self.tweens.pop(str(tag), None)
        for obj, prop, *_ in (t or {}).get("keys", []):
            live = self.live.get((obj, prop))
            if live and self.beat < live[2] + live[3] - 0.01:
                self.write(obj, prop, self.read(obj, prop))

    def run_until(self, beat):
        """Fire timers and tween repeats in time order, each at its exact beat."""
        for _ in range(5000):
            timer = min(self.timers, key=lambda t: t[0], default=None)
            loops = [(t["next"], tag) for tag, t in self.tweens.items() if t["repeat"] and t["seconds"] > 0]
            loop = min(loops, default=None)
            if timer and timer[0] <= beat + 1e-6 and (not loop or timer[0] <= loop[0] + 1e-6):
                self.timers.remove(timer)
                self.beat = timer[0]
                self.call("onTimerCompleted", timer[1], timer[2], timer[3])
            elif loop and loop[0] <= beat + 1e-6:
                self.beat = loop[0]
                self.repeat_tween(loop[1])
            else:
                break
        self.beat = beat

    # ---- API exposed to Lua
    def api(self):
        tl = self.tl

        def split(path):
            parts = str(path).split(".", 1)
            return (parts[0], parts[1]) if len(parts) == 2 else (parts[0], "value")

        def actor(i):
            if isinstance(i, (int, float)) or str(i).isdigit():
                return f"strum{int(num(i)) % 8}"
            return str(i)

        def make(tag, image=None, x=0, y=0, *a):
            tag = str(tag)
            self.sprites[tag] = {"hud": False}
            for prop, val in (("x", x), ("y", y), ("angle", 0), ("alpha", 1)):
                if isinstance(val, (int, float)):
                    self.props[(tag, prop)] = val
            if self.PROXY.match(tag) and len(a):
                self.props[(tag, "alpha")] = 1

        def camera(tag, cam="", *a):
            self.sprites.setdefault(str(tag), {})["hud"] = str(cam).lower() not in ("game", "camgame", "")

        def group(g, i, prop, *v):
            if str(g) in ("strumLineNotes", "playerStrums", "opponentStrums"):
                n = int(num(i)) + (4 if str(g) == "playerStrums" else 0)
                return f"strum{n}" if 0 <= n < 8 else None

        def set_group(g, i, prop, v=None, *a):
            o = group(g, i, prop)
            if o:
                self.write(o, prop, v)

        def get_group(g, i=0, prop="", *a):
            o = group(g, i, prop)
            if o:
                return self.read(o, prop)
            return None if str(g) == "strumLineNotes" else 0

        def tween(prop):
            return lambda tag, obj, v, t=0, e="linear", *a: self.write(
                *((split(obj)[0], split(obj)[1] + "." + prop) if "." in str(obj) else (obj, prop)),
                v, t, e)

        def note_tween(prop):
            return lambda tag, i, v, t=0, e="linear", *a: self.start_tween(
                tag, f"strumLineNotes.members[{int(num(i))}]", {prop: v}, t, {"ease": e})

        def trigger(name, v1="", v2="", *a):
            name_l = str(name).lower()
            if name_l == "add camera zoom":
                tl.trigger(self.beat, "beatzoom",
                           f"{fmt(num(v1, 0.015) or 0.015)},{fmt(num(v2, 0.03) or 0.03)}")
            elif name_l in ("camera flash", "flash camera", "flash"):
                tl.trigger(self.beat, "flash")
            elif name_l == "screen shake":
                tl.trigger(self.beat, "screenshake")
            else:
                tl.event(self.beat, name, v1, v2)

        def shader(script, func="", args=None, *a):
            if args is None:
                return
            vals = [args[i] for i in range(1, 7)]
            func = str(func)
            if func in ("createShader", "initShader"):
                self.shaders.kind[str(vals[0])] = str(vals[1])
            elif func == "setShaderVar":
                if vals[3] != "bool":
                    self.shaders.set(self.beat, 0, "linear", vals[0], vals[1], vals[2])
            elif func == "tweenShaderValue":
                self.shaders.set(self.beat, self.beats(vals[3]), ease_name(vals[4]),
                                 vals[0], vals[1], vals[2])
            elif func == "showOnlyStrums":
                only_strums(vals[0])

        def only_strums(on, *a):
            tl.set(self.beat, 0, "linear", "healthbaropacity", 100 if on else 0)

        def hud_pos(x, y, *a):
            if self.sampling:
                self.props[("camHUD", "x")], self.props[("camHUD", "y")] = x, y
            else:
                self.write("camHUD", "x", x)
                self.write("camHUD", "y", y)

        def tween_pos(i, x, y, t=0, *a):
            self.write(actor(i), "x", x, t)
            self.write(actor(i), "y", y, t)

        def tween_axis(axis):
            def f(i, v, angle=0, t=0, done=None, *a):
                self.write(actor(i), axis, v, t)
                self.write(actor(i), "angle", angle, t)
                if done and self.g[str(done)]:
                    self.g[str(done)](i)
            return f

        def run_timer(tag, t=1, loops=1, *a):
            count = int(num(loops, 1)) or 1
            self.timers = [t for t in self.timers if t[1] != str(tag)]
            for n in range(min(count, 500)):
                self.timers.append((self.beat + self.beats(t) * (n + 1), str(tag), n + 1, count - n - 1))

        def fade(i, v, t=0, *a):
            self.write(actor(i), "alpha", v, t)

        def add_sprite(tag, *a):
            tag = str(tag)
            if self.sprites.get(tag, {}).get("hud") and re.search("black|dark", tag, re.I):
                tl.set(self.beat, 0, "linear", "blackfade",
                       clamp(num(self.props.get((tag, "alpha"), 1)), 0, 1) * 100)

        return {
            "addLuaSprite": add_sprite,
            "print": lambda *a: None, "debugPrint": lambda *a: None,
            "setProperty": lambda p, v=None, *a: self.write(*split(p), v),
            "getProperty": lambda p, *a: self.read(*split(p)),
            "getPropertyFromGroup": get_group,
            "setPropertyFromGroup": set_group,
            "getPropertyFromClass": lambda *a: 0,
            "getColorFromHex": lambda *a: 0,
            "getSongPosition": lambda *a: self.beat * 60000 / self.bpm,
            "makeLuaSprite": make, "makeSprite": lambda t, *a: (make(t), t)[1],
            "setObjectCamera": camera,
            "doTweenX": tween("x"), "doTweenY": tween("y"), "doTweenAlpha": tween("alpha"),
            "doTweenAngle": tween("angle"), "doTweenZoom": tween("zoom"),
            "noteTweenX": note_tween("x"), "noteTweenY": note_tween("y"),
            "noteTweenAngle": note_tween("angle"), "noteTweenAlpha": note_tween("alpha"),
            "noteTweenDirection": note_tween("direction"),
            "triggerEvent": trigger,
            "callScript": shader,
            "cameraFlash": lambda *a: tl.trigger(self.beat, "flash"),
            "cameraShake": lambda *a: tl.trigger(self.beat, "screenshake"),
            "runTimer": run_timer,
            "startTween": self.start_tween, "cancelTween": self.cancel_tween,
            "cancelTimer": lambda tag, *a: self.timers.__setitem__(
                slice(None), [t for t in self.timers if t[1] != str(tag)]),
            "getRandomInt": lambda a=0, b=100, *x: self.random.randint(int(num(a)), int(max(num(a), num(b)))),
            "getRandomFloat": lambda a=0, b=1, *x: self.random.uniform(num(a), num(b)),
            "getRandomBool": lambda c=50, *x: self.random.random() * 100 < num(c, 50),
            "getActorX": lambda i, *a: self.read(actor(i), "x"),
            "getActorY": lambda i, *a: self.read(actor(i), "y"),
            "setActorX": lambda v, i, *a: self.write(actor(i), "x", v),
            "setActorY": lambda v, i, *a: self.write(actor(i), "y", v),
            "setActorAngle": lambda v, i, *a: self.write(actor(i), "angle", v),
            "setActorAlpha": lambda v, i, *a: self.write(actor(i), "alpha", v),
            "setActorProperty": lambda i, p, v, *a: self.write(actor(i), p, v),
            "tweenActorProperty": lambda i, p, v, t=0, e="linear", *a: self.write(actor(i), p, v, t, e),
            "tweenPos": tween_pos,
            "tweenPosXAngle": tween_axis("x"), "tweenPosYAngle": tween_axis("y"),
            "tweenFadeIn": fade, "tweenFadeOut": fade,
            "getHudX": lambda *a: self.read("camHUD", "x") if ("camHUD", "x") in self.props else 0,
            "getHudY": lambda *a: self.props.get(("camHUD", "y"), 0),
            "getHuxX": lambda *a: self.props.get(("camHUD", "x"), 0),
            "setHudPosition": hud_pos,
            "setHudZoom": lambda z, *a: self.write("camHUD", "zoom", z),
            "tweenHudZoom": lambda z, t=0, *a: self.write("camHUD", "zoom", z, t),
        }

    def call(self, name, *args):
        f = self.g[name]
        if f is None or not callable(f):
            return
        ok, err = self.g["__guard"](f, *args)
        if not ok:
            msg = f"{name}: {err}"[:160]
            key = re.sub(r"\d+", "", msg)
            if all(re.sub(r"\d+", "", w) != key for w in self.warnings):
                self.warnings.append(msg)

    def run(self):
        g, src = self.g, self.source
        for name, fn in self.api().items():
            g[name] = fn
        # define every other engine function the script mentions as "does nothing"
        defined = set(re.findall(r"function\s+([\w]+)\s*\(", src)) | set(
            re.findall(r"local\s+([\w]+)\s*=\s*function", src))
        stub = self.lua.eval("function(...) return 0 end")
        for name in set(re.findall(r"(?<![\w.:])([A-Za-z_]\w*)\s*\(", src)) - defined:
            if g[name] is None and name not in ("if", "while", "and", "or", "not", "return",
                                                "function", "elseif", "until"):
                g[name] = stub
        consts = dict(curStep=0, curBeat=0, curSection=0, bpm=self.bpm, curBpm=self.bpm,
                      crochet=60000 / self.bpm, stepCrochet=15000 / self.bpm, songPos=0,
                      downscroll=False, middlescroll=False, screenWidth=1280,
                      screenHeight=720, camHudAngle=0, showOnlyStrums=False,
                      flashingLights=True, scrollSpeed=2.5, difficulty=2, isStoryMode=False)
        for k, v in consts.items():
            g[k] = v
        for i in range(8):
            g[f"defaultStrum{i}X"], g[f"defaultStrum{i}Y"] = STRUM_X[i], STRUM_Y
        # make top-level "local x" visible so position tables can be watched
        code = re.sub(r"(?m)^local[ \t]+(?!function)([\w ,]+?)[ \t]*=", r"\1 =", src)
        code = re.sub(r"(?m)^local[ \t]+(?!function)([\w]+)[ \t]*(?=(--.*)?\r?$)", r"\1 = nil ", code)
        self.lua.execute(code)

        if re.search(r"function goodNoteHit[\s\S]{0,600}?noteTween", self.source):
            self.warnings.append("movement triggered by hitting notes is not converted")
        template = g["me"] is not None and g["mpf"] is not None
        kade = not template and (g["update"] is not None or g["stepHit"] is not None)
        self.call("onCreate")
        self.call("onCreatePost")
        if template:
            self.template()
            return
        self.call("start", "song")
        self.drain()
        self.simulate(kade)

    def drain(self):
        f = self.g["opponentNoteHit"]
        if f is None:
            return
        self.props[("health", "value")] = 1.0
        self.call("opponentNoteHit", 0, 0, "", False)
        lost = 1.0 - num(self.props.get(("health", "value"), 1.0))
        if lost > 0:
            self.tl.set(0, 0, "linear", "healthdrain", lost * 100)

    def last_step(self):
        steps = [256]
        for name, factor in (("curStep|step", 1), ("curBeat|beat", 4), ("curSection|section", 16)):
            for n in re.findall(rf"\b(?:{name})\b\s*[<>=~]=?\s*(\d+)", self.source):
                steps.append(int(n) * factor)
        return min(max(steps) + 64, 20000)

    def watch(self, previous):
        """Charts that edit their own target tables instead of calling tweens."""
        specs = {"targetnoteXPos": "x", "targetnoteYPos": "y", "targetnoteAngle": "angle",
                 "noteXPos": "x", "noteYPos": "y", "noteAngle": "angle"}
        for table, prop in specs.items():
            t = self.g[table]
            if t is None:
                continue
            for i in range(8):
                v = t[i + 1]
                if not isinstance(v, (int, float)):
                    continue
                pulse = not table.startswith("target")
                key = (table, i)
                old = previous.get(key)
                previous[key] = v
                if old is None or abs(v - old) <= 1e-3:
                    continue
                base = previous.setdefault(("base",) + key, old)
                default = {"x": STRUM_X[i], "y": STRUM_Y, "angle": 0}[prop]
                if pulse:
                    self.write(f"strum{i}", prop, default + v - base)
                    self.write(f"strum{i}", prop, default, 60 / self.bpm, "cubeOut")
                    t[i + 1] = previous[key] = base
                else:
                    self.write(f"strum{i}", prop, default + v - base, 0.35, "cubeOut")
        for name, mod in (("drunkLerp", "drunk"), ("targetNoteRotX", "centerrotatex"),
                          ("noteScale", "size")):
            v = self.g[name]
            if not isinstance(v, (int, float)):
                continue
            old = previous.get(name)
            previous[name] = v
            if old is None or abs(v - old) < 1e-4:
                continue
            if mod == "size":             # a pulse that eases back to normal
                base = previous.setdefault("basescale", old)
                self.tl.set(self.beat, 0, "linear", "size", (v / base - 1) * 100)
                self.tl.set(self.beat, 1, "outCubic", "size", 0)
                self.g[name] = previous[name] = base
            else:
                self.tl.set(self.beat, 1, "outCubic", mod,
                            math.radians(v) if mod == "centerrotatex" else v)

    def simulate(self, kade):
        g, previous, last = self.g, {}, self.last_step()
        frames = max(1, round(15 / self.bpm * 60)) if kade else 1
        swaying = False
        # charts that move strums every frame (not the proxy-sprite style, which is read directly)
        per_frame = (not kade and re.search(r"function onUpdate(Post)?\b", self.source)
                     and re.search(r"setPropertyFromGroup\(\s*'strumLineNotes'[^\n]*getSongPosition\(\)",
                                   self.source)
                     and not any(self.PROXY.match(t) for t in self.sprites))
        self.watch(previous)
        for step in range(last + 1):
            self.beat = step / 4
            g["curStep"], g["curBeat"], g["curSection"] = step, step // 4, step // 16
            g["songPos"] = self.beat * 60000 / self.bpm
            if step == 0:
                self.call("onSongStart")
            self.run_until(step / 4)
            if step % 16 == 0:
                self.call("onSectionHit")
            if step % 4 == 0:
                self.call("onBeatHit")
                self.call("beatHit", step // 4)
            self.call("onStepHit")
            self.call("stepHit", step)
            if kade:
                self.kade_frame(frames)
                if self.sway:
                    now = self.sway_active(step)
                    if now != swaying:
                        self.tl.set(self.beat, 0, "linear", "sway", int(now), 2)
                        swaying = now
            self.watch(previous)
            if per_frame:
                self.psych_frames()

    def psych_frames(self):
        """Run onUpdate at about 60 fps (so wrap checks fire on time), emit once per step."""
        end = self.beat
        frames = max(1, round(15 / self.bpm * 60))
        self.held = set()
        for n in range(frames):
            self.beat = end - (frames - 1 - n) / frames / 4
            self.g["songPos"] = self.beat * 60000 / self.bpm
            self.sampling_psych = True if n == frames - 1 else "between"
            self.call("onUpdate", 15 / self.bpm / frames)
            self.call("onUpdatePost", 15 / self.bpm / frames)
        self.beat, self.sampling_psych = end, True
        for obj, prop in list(self.held):        # written earlier in the step only
            self.write(obj, prop, self.props[(obj, prop)])
        self.held, self.sampling_psych = None, False

    def sway_active(self, step):
        ranges = re.findall(r"if curStep >=? (\d+) and curStep < (\d+) then\s+for i\s*=\s*4,\s*7 do"
                            r"\s+setActorX\([^\n]*math\.sin", self.source)
        return any(int(a) < step < int(b) for a, b in ranges)

    def kade_frame(self, frames):
        """Run update() at about 60 fps, then sample the result once per step."""
        self.sampling = True
        for n in range(frames):
            self.g["songPos"] = (self.beat + n / frames / 4) * 60000 / self.bpm
            self.call("update", 1 / 60)
        self.sampling = False
        for mod, value in (("hudr", num(self.g["camHudAngle"])),
                           ("hudx", -num(self.props.get(("camHUD", "x"), 0)) / 2),
                           ("hudy", num(self.props.get(("camHUD", "y"), 0)) / 2)):
            self.tl.set(self.beat, 0.25, "linear", mod, value)
        only = self.g["showOnlyStrums"]
        if isinstance(only, bool):
            self.tl.set(self.beat, 0, "linear", "healthbaropacity", 100 if only else 0)

    # ---- Mirin/Taro "TEMPLATE" charts: read the me/set/mpf tables
    def template(self):
        g, tl = self.g, self.tl
        same = self.lua.eval("function(a,b) return a==b end")
        names = [k + n for k in ("in", "out", "inOut") for n in
                 ("Quad", "Cubic", "Quart", "Quint", "Sine", "Expo", "Circ", "Back", "Elastic", "Bounce")]

        def easing(f):
            return next((n for n in names if g[n] is not None and same(g[n], f)), "linear")

        rows = [(num(r[1]), n, r) for n, r in enumerate((g["mods"] or {}).values())]
        base_xmod = next((num(r[4]) for _, _, r in rows if r[5] == "xmod" and num(r[1]) == 0), 1) or 1

        def convert(mod, v):
            if re.match(r"a?movex|transformx|camx|colspacing|spacing|addx", mod):
                return v / 2
            if re.match(r"a?movey|transformy|camy", mod):
                return -v / 2
            if mod.startswith("xmod"):
                return v / base_xmod
            return v

        def default(mod):
            if mod.startswith(("xmod", "alpha", "scale", "wigglefreq")):
                return 1
            return {"colspacing": 56, "spacing": 310}.get(mod, 0)

        for beat, _, r in sorted(rows, key=lambda x: (x[0], x[1])):
            mod = str(r[5])
            player = int(num(r["pn"] or r["plr"]))
            start = r["startVal"]
            tl.set(beat, num(r[2]), easing(r[3]), mod, convert(mod, num(r[4])), player,
                   start=None if start is None else convert(mod, num(start)),
                   default=default(mod))

        info = self.lua.eval("function(f) local i = debug.getinfo(f,'S') "
                             "return i.linedefined, i.lastlinedefined end")
        lines = self.source.split("\n")
        for r in (g["perframe"] or {}).values():
            a, b = num(r[1]), num(r[2])
            first, lastline = info(r[3])
            body = "\n".join(lines[first - 1:lastline])

            def flag(mod, value, beat, player=0, length=0, start=None):
                tl.set(beat, length, "linear", mod, value, player, start=start)

            if "scrollerpos" in body:
                flag("scroller", 1, a)
                flag("scrollerpos", b - a, a, length=b - a, start=0)
                flag("scroller", 0, b)
            elif "pingpong" in body:
                for n in range(int((b - a) // 4)):
                    t = a + n * 4
                    side = 2 if (n * 4) % 32 >= 16 else 1
                    flag("pingpong", 1, t, side)
                    flag("pingpong", 0, t, 3 - side)
                    flag("pingdir", (1 if side == 1 else -1) * (-1 if n % 2 else 1), t, side)
                    flag("pingmode", int(n * 4 >= 32), t)
                flag("pingpong", 0, b)
            elif re.search(r"activeMods\[pn\]\.halo", body):
                flag("halo", 1, a)
                flag("haloorigin", a, a)
                flag("halo", 0, b)
            elif "math.tan" in body:
                m = re.search(r"beat > (\d+)", body)
                if m:
                    flag("sway", 1, a, 1)
                    flag("sway", 0, float(m[1]), 1)
                    flag("sway", 1, float(m[1]), 2)
                else:
                    flag("sway", 1, a)
                flag("sway", 0, b)
            else:
                self.warnings.append(f"per-frame function at beats {fmt(a)}-{fmt(b)} not converted")

# ---------------------------------------------------------------- HX

def convert_hx(source, bpm):
    """HScript charts that list events as [step, length, target, start, ease, shader, property]."""
    tl = Timeline()
    shaders = Shaders(tl)
    for name, kind in re.findall(r'add\w*Shader\(\s*"(\w+)"\s*,\s*"([\w ]+)"', source):
        shaders.kind[name] = kind
    n = r"\s*(-?[\d.]+)\s*,"
    rows = re.findall(r"\[" + n * 4 + r'\s*"(\w+)"\s*,\s*"(\w+)"\s*,\s*"(\w+)"\s*\]', source)
    for step, length, target, start, ease, name, prop in sorted(rows, key=lambda r: float(r[0])):
        shaders.set(float(step) / 4, float(length) / 4, ease_name(ease), name, prop,
                    float(target), float(start))
    # ending: black bars closing over the screen + camera push
    end = re.search(r"curStep >= (\d+)[^\n]*\s+\w*Ending\w*\(", source)
    if end:
        secs = re.search(r"ENDING_DURATION\w*(?::Float)?\s*=\s*([\d.]+)", source)
        beat, length = int(end[1]) / 4, float(secs[1] if secs else 0.5) * bpm / 60
        tl.set(beat, length, "inQuad", "blackfade", 100)
        zoom = re.search(r"camGame\.zoom \+ ([\d.]+)", source)
        if zoom:
            tl.set(beat, length, "inQuad", "camz", 100 + float(zoom[1]) * 100, default=100)
    if not rows:
        raise ValueError("no event table found; this HX layout is not supported")
    return tl, []

# ---------------------------------------------------------------- HScript interpreter (modManager charts)

HX_TOKEN = re.compile(r"""(?P<skip>\s+|//[^\n]*|/\*.*?\*/)|(?P<num>0x[0-9a-fA-F]+|\d+\.\d+|\d+)
    |(?P<str>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|(?P<name>[A-Za-z_]\w*)
    |(?P<op>\.\.\.|->|=>|\?\?|\?\.|==|!=|<=|>=|&&|\|\||\+\+|--|\+=|-=|\*=|/=|[-+*/%=<>!?:.,;(){}\[\]&|^~#@$\\])""",
    re.X | re.S)
HX_PRIORITY = {"||": 1, "&&": 2, "??": 3, "==": 4, "!=": 4, "<": 4, ">": 4, "<=": 4, ">=": 4,
               "...": 5, "+": 6, "-": 6, "*": 7, "/": 7, "%": 7}

class Nothing:
    """Any engine object the converter does not care about."""
    def __getattr__(self, name): return self
    def __call__(self, *a): return self
    def __bool__(self): return False
    def __float__(self): return 0.0
    def __iter__(self): return iter(())
    def _zero(self, *a): return 0.0
    __add__ = __radd__ = __sub__ = __rsub__ = __mul__ = __rmul__ = __truediv__ = _zero
    __rtruediv__ = __mod__ = __rmod__ = __neg__ = _zero

NOTHING = Nothing()

class HxReturn(Exception):
    def __init__(self, value): self.value = value

class Hx:
    """Parses HScript into Python closures; each closure takes a list of scopes."""

    def __init__(self, source):
        self.tokens, pos = [], 0
        while pos < len(source):
            m = HX_TOKEN.match(source, pos)
            if not m:
                raise ValueError(f"cannot read HX near: {source[pos:pos + 30]!r}")
            if m.lastgroup != "skip":
                self.tokens.append((m.lastgroup, m.group()))
            pos = m.end()
        self.i = 0
        self.steps = 0

    def peek(self, ahead=0):
        j = self.i + ahead
        return self.tokens[j][1] if j < len(self.tokens) else None

    def take(self, expected=None):
        kind, text = self.tokens[self.i]
        if expected and text != expected:
            raise ValueError(f"HX syntax: expected {expected!r}, found {text!r}")
        self.i += 1
        return text

    def accept(self, text):
        if self.peek() == text:
            self.i += 1
            return True
        return False

    def program(self):
        body = []
        while self.peek() is not None:
            body.append(self.statement())
        return body

    def skip_type(self):
        if not self.accept(":"):
            return
        depth = 0
        while self.peek() is not None:
            t = self.peek()
            if depth == 0 and t in ("=", ";", ",", ")", "{", "in"):
                return
            depth += {"<": 1, "(": 1, ">": -1, ")": -1}.get(t, 0)
            self.take()

    @staticmethod
    def truth(v):
        return bool(v)

    def statement(self):
        t = self.peek()
        if t in ("import", "using"):
            while self.take() != ";":
                pass
            return lambda s: None
        if t in ("public", "private", "static", "inline", "override"):
            self.take()
            return self.statement()
        if t in ("var", "final"):
            self.take()
            name = self.take()
            self.skip_type()
            value = self.expression() if self.accept("=") else (lambda s: None)
            self.accept(";")
            return lambda s: s[-1].__setitem__(name, value(s))
        if t == "function" and self.peek(1) != "(":
            self.take()
            name = self.take()
            fn = self.function()
            return lambda s: s[-1].__setitem__(name, fn(s))
        if t == "{":
            self.take()
            body = []
            while not self.accept("}"):
                body.append(self.statement())

            def block(s):
                inner = s + [{}]
                for st in body:
                    st(inner)
            return block
        if t == "if":
            self.take()
            self.take("(")
            cond = self.expression()
            self.take(")")
            yes = self.statement()
            no = self.statement() if self.accept("else") else (lambda s: None)
            return lambda s: yes(s) if self.truth(cond(s)) else no(s)
        if t == "for":
            self.take()
            self.take("(")
            name = self.take()
            self.take("in")
            items = self.expression()
            self.take(")")
            body = self.statement()

            def loop(s):
                for item in list(items(s)):
                    body(s + [{name: item}])
            return loop
        if t == "while":
            self.take()
            self.take("(")
            cond = self.expression()
            self.take(")")
            body = self.statement()

            def repeat(s):
                count = 0
                while self.truth(cond(s)) and count < 100000:
                    body(s)
                    count += 1
            return repeat
        if t == "switch":
            return self.switch()
        if t == "return":
            self.take()
            value = (lambda s: None) if self.peek() in (";", "}") else self.expression()
            self.accept(";")

            def give(s):
                raise HxReturn(value(s))
            return give
        if t == ";":
            self.take()
            return lambda s: None
        e = self.expression()
        self.accept(";")
        return e

    def switch(self):
        self.take("switch")
        subject = self.expression()
        self.take("{")
        cases, default = [], None
        while not self.accept("}"):
            word = self.take()
            values = []
            if word == "case":
                values.append(self.expression())
                while self.accept(",") or self.accept("|"):
                    values.append(self.expression())
            self.take(":")
            body = []
            while self.peek() not in ("case", "default", "}"):
                body.append(self.statement())
            if word == "case":
                cases.append((values, body))
            else:
                default = body

        def run(s):
            v = subject(s)
            body = next((b for vals, b in cases if any(x(s) == v for x in vals)), default)
            for st in body or []:
                st(s)
        return run

    def function(self):
        """Parse '(args) [:Type] [->] body' and return a maker of Python functions."""
        self.take("(")
        names = []
        while not self.accept(")"):
            self.accept("?")
            names.append(self.take())
            self.skip_type()
            if self.accept("="):
                self.expression()
            self.accept(",")
        self.skip_type()
        self.accept("->")
        body = self.statement() if self.peek() == "{" else self.expression()

        def make(s):
            def call(*args):
                self.steps += 1
                if self.steps > 2000000:
                    raise RuntimeError("script loop limit")
                scope = dict.fromkeys(names)
                scope.update(zip(names, args))
                try:
                    return body(s + [scope])
                except HxReturn as r:
                    return r.value
            return call
        return make

    def is_arrow(self):
        depth, j = 0, self.i
        while j < len(self.tokens):
            t = self.tokens[j][1]
            depth += {"(": 1, ")": -1}.get(t, 0)
            if depth == 0:
                return j + 1 < len(self.tokens) and self.tokens[j + 1][1] == "->"
            j += 1
        return False

    def expression(self):
        left = self.ternary()
        op = self.peek()
        if op in ("=", "+=", "-=", "*=", "/="):
            self.take()
            value = self.expression()
            get, put = left, getattr(left, "put", None)
            if put is None:
                raise ValueError("HX syntax: cannot assign here")

            def assign(s):
                v = value(s)
                if op != "=":
                    v = self.operate(op[0], get(s), v)
                put(s, v)
                return v
            return assign
        return left

    def ternary(self):
        cond = self.binary(1)
        if not self.accept("?"):
            return cond
        yes = self.expression()
        self.take(":")
        no = self.expression()
        return lambda s: yes(s) if self.truth(cond(s)) else no(s)

    def binary(self, level):
        left = self.unary()
        while HX_PRIORITY.get(self.peek(), 0) >= level:
            op = self.take()
            right = self.binary(HX_PRIORITY[op] + 1)
            # hscript reads "a * flag ? b : c" as "a * (flag ? b : c)"
            if op in ("*", "/") and self.accept("?"):
                flag, yes = right, self.expression()
                self.take(":")
                no = self.expression()
                right = (lambda f, y, n: lambda s: y(s) if self.truth(f(s)) else n(s))(flag, yes, no)
            left = self.combine(op, left, right)
        return left

    def combine(self, op, a, b):
        if op == "&&":
            return lambda s: self.truth(a(s)) and self.truth(b(s))
        if op == "||":
            return lambda s: self.truth(a(s)) or self.truth(b(s))
        return lambda s: self.operate(op, a(s), b(s))

    @staticmethod
    def operate(op, a, b):
        if op == "??":
            return b if a is None else a
        if op == "==":
            return a == b
        if op == "!=":
            return a != b
        if op == "+" and (isinstance(a, str) or isinstance(b, str)):
            return f"{a}{b}"
        a, b = num(a), num(b)
        if op == "...":
            return range(int(a), int(b))
        if op in ("/", "%"):
            return 0.0 if b == 0 else a / b if op == "/" else math.fmod(a, b)
        return {"+": lambda: a + b, "-": lambda: a - b, "*": lambda: a * b,
                "<": lambda: a < b, ">": lambda: a > b,
                "<=": lambda: a <= b, ">=": lambda: a >= b}[op]()

    def unary(self):
        if self.accept("-"):
            v = self.unary()
            return lambda s: -num(v(s))
        if self.accept("!"):
            v = self.unary()
            return lambda s: not self.truth(v(s))
        if self.peek() in ("++", "--"):
            delta = 1 if self.take() == "++" else -1
            v = self.unary()

            def step(s):
                v.put(s, num(v(s)) + delta)
                return v(s)
            return step
        return self.postfix()

    def postfix(self):
        e = self.primary()
        while True:
            if self.accept(".") or self.accept("?."):
                e = self.member(e, self.take())
            elif self.accept("["):
                key = self.expression()
                self.take("]")
                e = self.index(e, key)
            elif self.accept("("):
                args = []
                while not self.accept(")"):
                    args.append(self.expression())
                    self.accept(",")
                e = self.invoke(e, args)
            elif self.peek() in ("++", "--"):
                delta = 1 if self.take() == "++" else -1
                e = self.bump(e, delta)
            else:
                return e

    @staticmethod
    def bump(e, delta):
        def run(s):
            old = num(e(s))
            e.put(s, old + delta)
            return old
        return run

    @staticmethod
    def invoke(fn, args):
        def run(s):
            f = fn(s)
            values = [a(s) for a in args]
            return f(*values) if callable(f) else NOTHING
        return run

    @staticmethod
    def member(obj, name):
        def get(s):
            o = obj(s)
            if isinstance(o, dict):
                return o.get(name, NOTHING)
            if isinstance(o, (list, str)):
                if name == "length":
                    return len(o)
                return o.append if name == "push" else NOTHING
            return NOTHING if name.startswith("_") else getattr(o, name, NOTHING)

        def put(s, v):
            o = obj(s)
            if isinstance(o, dict):
                o[name] = v
            elif not isinstance(o, Nothing) and v is not NOTHING and not name.startswith("_"):
                setattr(o, name, v)
        get.put = put
        return get

    @staticmethod
    def index(obj, key):
        def get(s):
            try:
                k = key(s)
                return obj(s)[int(k) if isinstance(k, float) else k]
            except (KeyError, IndexError, TypeError):
                return NOTHING

        def put(s, v):
            o, k = obj(s), key(s)
            if isinstance(o, (list, dict)):
                o[int(k) if isinstance(k, float) else k] = v
        get.put = put
        return get

    def primary(self):
        kind, t = self.tokens[self.i]
        if t == "(":
            if self.is_arrow():
                return self.function()
            self.take()
            e = self.expression()
            self.skip_type()
            self.take(")")
            return lambda s: e(s)
        if t == "function":
            self.take()
            return self.function()
        self.take()
        if t in ("cast", "untyped"):
            return self.expression()
        if kind == "num":
            value = int(t, 16) if t.startswith("0x") else float(t) if "." in t else int(t)
            return lambda s: value
        if kind == "str":
            text = t[1:-1]
            return lambda s: text
        if t == "[":
            items = []
            while not self.accept("]"):
                items.append(self.expression())
                self.accept(",")
            return lambda s: [x(s) for x in items]
        if t == "{":
            pairs = []
            while not self.accept("}"):
                key = self.take().strip("\"'")
                self.take(":")
                pairs.append((key, self.expression()))
                self.accept(",")
            return lambda s: {k: v(s) for k, v in pairs}
        if t == "new":
            kind_name = self.take()
            if self.accept("<"):
                while self.take() != ">":
                    pass
            while self.accept("."):
                kind_name = self.take()
            self.take("(")
            while not self.accept(")"):
                self.expression()
                self.accept(",")
            return lambda s: s[0]["new " + kind_name]() if "new " + kind_name in s[0] else NOTHING
        if t in ("true", "false", "null"):
            value = {"true": True, "false": False, "null": None}[t]
            return lambda s: value
        if kind != "name":
            raise ValueError(f"HX syntax: unexpected {t!r}")

        def get(s):
            for scope in reversed(s):
                if t in scope:
                    return scope[t]
            return NOTHING

        def put(s, v):
            for scope in reversed(s):
                if t in scope:
                    scope[t] = v
                    return
            s[0][t] = v
        get.put = put
        return get

# ---------------------------------------------------------------- modManager HX charts

class Obj:
    def __init__(self, **fields):
        self.__dict__.update(fields)

class Field:
    """A player's whole strum field (getFieldFromID)."""
    def __init__(self, chart, player):
        self.__dict__.update(chart=chart, player=player, _alpha=1.0, baseAlpha=1.0)

    def fade(self, value, beats):
        self.__dict__["_alpha"] = value
        self.chart.tl.set(self.chart.beat, beats, "linear", "alpha",
                          clamp(value, 0, 1), self.player, default=1)

    alpha = property(lambda self: self._alpha)

    def __setattr__(self, name, value):
        if name == "alpha":
            self.fade(num(value), 0)
        else:
            self.__dict__[name] = value

class ModManagerChart:
    def __init__(self, source, bpm, choices):
        self.tl, self.bpm, self.beat, self.step = Timeline(), bpm, 0.0, 0
        self.source, self.choices = source, choices
        self.queue, self.funcs, self.values, self.active = [], [], {}, {}
        self.skipped, self.end, self.in_beat = set(), 0, False
        self.fields = {0: Field(self, 2), 1: Field(self, 1)}   # engine: 0 = bf, 1 = dad

    # ---- mod names and units
    def targets(self, mod, v):
        m = re.match(r"transform(\d?)([XYZ])$", mod)
        if m:
            col, axis = m.groups()
            if axis == "X":
                return [("movex" + col, v / 2, 0)]
            if axis == "Y":
                return [("movey" + col, -v / 2, 0)]
            return [(f"transform{col}z", clamp(v, -1, 3), 0)]
        m = re.match(r"localrotate([XYZ])$", mod)
        if m:
            return [("centerrotate" + m[1].lower(), v, 0)]
        if mod == "miniX":
            return [("scalex", 1 - v, 1)]
        if mod == "miniY":
            return [("scaley", 1 - v, 1)]
        if mod == "mini":
            return [("size", -v * 50, 0)]
        if mod == "squish":
            return [("scalex", 1 + v * 0.5, 1), ("scaley", 1 - v * 0.5, 1)]
        low = mod.lower()
        if low == "opponentswap":
            return [("opponentswap", v, 0)]
        if re.match(r"(confusion|reverse|alpha|dark|stealth|path)[0-3]?$", low):
            return [(low, v, 1 if low.startswith("alpha") else 0)]
        if low in ("drunk", "tipsy", "beat", "flip", "invert", "split", "cross", "alternate",
                   "wave", "brake", "hidden", "hiddenoffset", "sudden", "suddenoffset", "dizzy"):
            return [(low, v, 0)]
        self.skipped.add(mod)
        return []

    def apply(self, mod, value, player, length=0, ease="linear"):
        value, who = num(value), {0: 2, 1: 1}.get(int(num(player, -1)), 0)
        self.values[(mod, who)] = value
        for name, v, default in self.targets(mod, value):
            layer = "squish" if mod == "squish" else "mini" if mod.startswith("mini") else "base"
            self.tl.set(self.beat, length, ease, name, v, who, default=default,
                        layer=layer, how="mul" if default == 1 and name.startswith("scale") else "add")

    # ---- functions the script calls
    def queue_set(self, step, mod, value, player=-1, *a):
        self.add(num(step), lambda: self.apply(mod, value, player))

    def queue_ease(self, start, end, mod, value, ease="linear", player=-1, *a):
        start, end = num(start), num(end)

        def run():
            self.active[(mod, player)] = (end, value, ease_name(ease))
            self.apply(mod, value, player, (end - self.step) / 4, ease_name(ease))
        self.add(start, run, end)

    def add(self, step, run, end=None):
        if not self.in_beat:
            self.end = max(self.end, end or step)
        self.queue.append((step, len(self.queue), run))

    def queue_func(self, start, end, fn, *a):
        self.funcs.append({"start": num(start), "end": num(end), "fn": fn, "mods": set()})
        self.end = max(self.end, num(end))

    def queue_once(self, step, fn, *a):
        self.add(num(step), lambda: fn(NOTHING, self.step))

    def set_value(self, mod, value, player=-1, *a):
        length = 0
        for f in self.current:
            f["mods"].add((mod, player))
            length = 0.5                       # sampled every 2 steps, so blend between samples
        self.apply(mod, value, player, length)

    def get_value(self, mod, player=0, *a):
        who = {0: 2, 1: 1}.get(int(num(player)), 0)
        return self.values.get((mod, who), self.values.get((mod, 0), 0))

    def tween(self, target, props, seconds=0, *a):
        if isinstance(target, Field) and "alpha" in props:
            target.fade(num(props["alpha"]), num(seconds) * self.bpm / 60)
        return NOTHING

    def run(self):
        hx = Hx(self.source)
        body = hx.program()
        flx = Obj(elapsed=0.0)
        math_api = Obj(sin=math.sin, cos=math.cos, tan=math.tan, abs=abs, floor=math.floor,
                       ceil=math.ceil, round=round, max=max, min=min, pow=math.pow,
                       sqrt=math.sqrt, PI=math.pi)
        g = {
            "modManager": Obj(queueSet=self.queue_set, queueEase=self.queue_ease,
                              queueFunc=self.queue_func, queueFuncOnce=self.queue_once,
                              setValue=self.set_value, getValue=self.get_value),
            "ClientPrefs": Obj(modcharts=True, downScroll=False, lowQuality=False,
                               opponentStrums=True, middleScroll=False, flashing=True),
            "FlxTween": Obj(tween=self.tween), "FlxG": flx, "Math": math_api,
            "FlxAngle": Obj(TO_RAD=math.pi / 180, TO_DEG=180 / math.pi),
            "getFieldFromID": lambda i, *a: self.fields.get(int(num(i)), NOTHING),
            "crotchet": 60000 / self.bpm, "curStep": 0, "curBeat": 0, **self.choices,
        }
        self.current = []
        scopes = [g]
        for statement in body:
            statement(scopes)

        def call(*names, args=()):
            for name in names:
                if callable(g.get(name)):
                    g[name](*args)

        call("onLoad", "onCreate", "create")
        call("onCreatePost", "postCreate")
        compare = [int(n) * f for names, f in (("curStep", 1), ("curBeat", 4))
                   for n in re.findall(rf"\b{names}\b\s*[<>=]=?\s*(\d+)", self.source)]
        self.end = max([self.end] + compare)

        step = 0
        while step <= min(self.end + 32, 20000):
            self.step, self.beat = step, step / 4
            g["curStep"], g["curBeat"] = step, step // 4
            if step == 0:
                call("onSongStart")
            while True:                                 # events due now, in step order
                due = sorted(q for q in self.queue if q[0] <= step) if self.queue else []
                if not due:
                    break
                self.queue = [q for q in self.queue if q[0] > step]
                for _, _, run in due:
                    run()
            for f in self.funcs:
                if f["start"] <= step <= f["end"] and (step - int(f["start"])) % 2 == 0:
                    flx.elapsed = 2 * 15 / self.bpm
                    self.current = [f]
                    f["fn"](NOTHING, step)
                    self.current = []
                if int(f["end"]) == step:               # resume eases the function overrode
                    for key in f["mods"]:
                        end, value, ease = self.active.get(key, (0, 0, "linear"))
                        if end > step:
                            self.apply(key[0], value, key[1], (end - step) / 4, ease)
            if step % 4 == 0:
                self.in_beat = True
                call("onBeatHit", "beatHit")
                self.in_beat = False
            call("onStepHit", "stepHit")
            step += 1
        warnings = []
        if self.skipped:
            warnings.append("no engine equivalent, skipped: " + ", ".join(sorted(self.skipped)))
        return self.tl, warnings

def ask_choices(source):
    """Charts may branch on things like the selected character; ask which to convert."""
    found = {}
    for name, value in re.findall(r"""\b([A-Za-z_]\w*)\s*==\s*["']([^"'\n]+)["']""", source):
        if not re.search(rf"\b(var|final)\s+{name}\b", source):
            options = found.setdefault(name, [])
            if value not in options:
                options.append(value)
    for name, options in found.items():
        try:
            text = input(f"  {name}? {' / '.join(options)} [Enter = {options[0]}]: ").strip()
        except EOFError:
            text = ""
        found[name] = next((o for o in options if o.lower() == text.lower()), options[0])
    return found

# ---------------------------------------------------------------- V-Slice (.hxc) charts

V_LEFT = {1: 48, 2: 688}          # default strumline x (opponent, player) at 1280 wide
V_Y = 24

class Names:
    """FlxEase.bounceOut -> "bounceOut"."""
    def __getattr__(self, name):
        return name

class Part:
    """An object whose property changes (set or tweened) become events."""
    def __init__(self, chart, emit, **values):
        self.__dict__.update(chart=chart, emit=emit, values=values)

    def __getattr__(self, name):
        return self.__dict__["values"].get(name, NOTHING)

    def __setattr__(self, name, value):
        self.change(name, value, 0, "linear")

    def change(self, name, value, beats, ease):
        if name == "visible":
            name, value = "alpha", 1.0 if value else 0.0
        if name in self.values:
            self.values[name] = num(value)
            self.emit(name, num(value), beats, ease)

class VStrumline(Part):
    def __init__(self, chart, side):
        super().__init__(chart, self.moved, x=V_LEFT[side], y=V_Y, alpha=1.0, angle=0.0)
        tl = chart.tl

        def scaled(prop, v, beats, ease):
            tl.set(chart.beat, beats, ease, "scale" + prop, v, side, default=1, how="mul", layer="line")
            if prop == "x":                      # spacing grows from the left edge
                for col in range(4):
                    tl.set(chart.beat, beats, ease, f"movex{col}", col * 112 * (v - 1) / 2,
                           side, layer="spacing")

        def note(col):
            x, y = V_LEFT[side] + 112 * col, V_Y

            def emit(prop, v, beats, ease):
                if prop == "x":
                    tl.set(chart.beat, beats, ease, f"movex{col}", (v - x) / 2, side)
                elif prop == "y":
                    tl.set(chart.beat, beats, ease, f"movey{col}", -(v - y) / 2, side)
                elif prop == "angle":
                    tl.set(chart.beat, beats, ease, f"confusion{col}", v, side)
                elif prop == "alpha":
                    tl.set(chart.beat, beats, ease, f"alpha{col}", clamp(v, 0, 1), side, default=1)
            return Part(chart, emit, x=x, y=y, alpha=1.0, angle=0.0)

        self.__dict__.update(side=side, width=448, strumlineScale=Part(chart, scaled, x=1.0, y=1.0),
                             notes_=[note(i) for i in range(4)])

    def moved(self, prop, v, beats, ease):
        tl, beat, side = self.chart.tl, self.chart.beat, self.side
        if prop == "x":
            tl.set(beat, beats, ease, "movex", (v - V_LEFT[side]) / 2, side)
        elif prop == "y":
            tl.set(beat, beats, ease, "movey", -(v - V_Y) / 2, side)
        elif prop == "angle":
            tl.set(beat, beats, ease, "confusion", v, side)
        elif prop == "alpha":
            tl.set(beat, beats, ease, "alpha", clamp(v, 0, 1), side, default=1)

    def getByIndex(self, i, *a):
        return self.notes_[int(num(i)) % 4]

def hxc_members(source):
    """Split a class file into functions and fields, so unrelated code cannot break parsing."""
    lines, skipping = [], []
    for line in source.split("\n"):
        word = line.strip()
        if word.startswith("#if"):
            skipping.append(True)
        elif word.startswith("#else") and skipping:
            skipping[-1] = False
        elif word.startswith("#end") and skipping:
            skipping.pop()
        else:
            lines.append("" if any(skipping) else line)
    tokens = Hx("\n".join(lines)).tokens

    def closing(j, a, b):
        depth = 0
        while j < len(tokens):
            depth += {a: 1, b: -1}.get(tokens[j][1], 0)
            if depth == 0:
                return j
            j += 1
        raise ValueError("unbalanced brackets in HXC")

    functions, fields, i, depth = {}, [], 0, 0
    while i < len(tokens):
        t = tokens[i][1]
        if t == "function" and tokens[i + 1][0] == "name":
            name, j = tokens[i + 1][1], closing(i + 2, "(", ")")
            while tokens[j][1] != "{":
                j += 1
            end = closing(j, "{", "}")
            functions.setdefault(name, tokens[i:end + 1])
            i = end + 1
            continue
        if depth == 1 and t in ("var", "final"):
            j = i
            while tokens[j][1] != ";":
                j += 1
            fields.append(tokens[i:j + 1])
            i = j + 1
            continue
        depth += {"{": 1, "}": -1}.get(t, 0)
        i += 1
    return functions, fields

def parse_tokens(tokens):
    hx = Hx("")
    hx.tokens = tokens
    return hx, hx.program()

class VSliceChart:
    def __init__(self, source, bpm):
        self.tl, self.bpm, self.beat, self.source = Timeline(), bpm, 0.0, source
        self.pending, self.warnings = [], []          # [beat, owner, function]

    def later(self, seconds, owner, fn):
        self.pending.append([self.beat + num(seconds) * self.bpm / 60, owner, fn])

    def tween(self, target, props, seconds=1, options=None, *a):
        options = options if isinstance(options, dict) else {}
        if isinstance(target, Part) and isinstance(props, dict):
            ease = options.get("ease")
            ease = ease_name(ease if isinstance(ease, str) else "linear")
            for name, value in props.items():
                target.change(name, value, num(seconds) * self.bpm / 60, ease)
        if callable(options.get("onComplete")):
            self.later(seconds, target, options["onComplete"])

    def cancel(self, target, *a):
        self.pending = [p for p in self.pending if p[1] is not target]

    def camera(self, prefix, base_zoom):
        def emit(prop, v, beats, ease):
            args = (self.beat, beats, ease)
            if prop == "zoom":
                self.tl.set(*args, prefix + "z", v / base_zoom * 100, default=100)
            elif prop == "angle":
                self.tl.set(*args, prefix + "r", v)
            elif prop == "alpha" and prefix == "hud":
                self.tl.set(*args, "hudopacity", (1 - clamp(v, 0, 1)) * 100)
            elif prop in ("x", "y"):
                self.tl.set(*args, prefix + prop, -v / 2 if prop == "x" else v / 2)
        cam = Part(self, emit, zoom=1.0, angle=0.0, alpha=1.0, x=0.0, y=0.0)
        cam.__dict__.update(flash=lambda *a: self.tl.trigger(self.beat, "flash"),
                            shake=lambda *a: self.tl.trigger(self.beat, "screenshake"))
        return cam

    def safe(self, name, fn, *args):
        try:
            fn(*args)
        except Exception as error:
            text = f"{name}: {error}"[:150]
            if not any(w.startswith(name + ":") for w in self.warnings):
                self.warnings.append(text)

    def run(self):
        functions, fields = hxc_members(self.source)
        lines = {1: VStrumline(self, 1), 2: VStrumline(self, 2)}
        cam_game, cam_hud = self.camera("cam", 1.0), self.camera("hud", 1.0)
        state = Obj(playerStrumline=lines[2], opponentStrumline=lines[1], camGame=cam_game,
                    camHUD=cam_hud, isMinimalMode=False, isGameOverState=False,
                    isChartingMode=False, isBotPlayMode=False, isPracticeMode=False)
        conductor = Obj(stepLengthMs=15000 / self.bpm, beatLengthMs=60000 / self.bpm,
                        crochet=60000 / self.bpm, bpm=self.bpm, songPosition=0.0)

        class Timer:
            def start(timer, seconds=1, fn=None, loops=1, *a):
                for n in range(min(int(num(loops, 1)) or 1, 200)):
                    if callable(fn):
                        self.later(num(seconds) * (n + 1), timer, lambda f=fn: f(timer))
                return timer

        g = {
            "PlayState": Obj(instance=state), "Conductor": Obj(instance=conductor),
            "FlxG": Obj(width=1280, height=720, camera=cam_game),
            "FlxTween": Obj(tween=self.tween, cancelTweensOf=self.cancel),
            "FlxEase": Names(), "new FlxTimer": Timer,
            "Constants": Obj(STRUMLINE_X_OFFSET=48, STRUMLINE_Y_OFFSET=24),
            "Math": Obj(sin=math.sin, cos=math.cos, tan=math.tan, abs=abs, floor=math.floor,
                        ceil=math.ceil, round=round, max=max, min=min, pow=math.pow,
                        sqrt=math.sqrt, PI=math.pi),
            "modchartEnabled": True, "isStoryMode": False,
        }
        scopes = [g]
        for tokens in fields:
            try:
                for st in parse_tokens(tokens)[1]:
                    st(scopes)
            except Exception:
                pass                                   # fields we cannot read stay empty
        parsers = []
        for name, tokens in functions.items():
            if name in ("new", "onSongRetry", "onGameOver", "onDestroy"):
                continue
            try:
                hx, body = parse_tokens(tokens)
                parsers.append(hx)
                for st in body:
                    st(scopes)
            except Exception as error:
                if any("Strumline" in t for _, t in tokens) or name.startswith("on"):
                    self.warnings.append(f"could not read function {name}: {error}"[:150])
        g.setdefault("modchartEnabled", True)

        def call(name, event=None):
            if callable(g.get(name)):
                for hx in parsers:
                    hx.steps = 0
                self.safe(name, g[name], *([] if event is None else [event]))

        nothing = lambda *a: None
        call("onCreate", Obj(cancel=nothing))
        call("onCountdownStart", Obj(cancel=nothing))
        numbers = [int(n) for group in re.findall(r"\bcase\s+([\d\s,]+):", self.source)
                   for n in re.findall(r"\d+", group)]
        numbers += [int(n) * f for word, f in (("step", 1), ("curStep", 1), ("beat", 4), ("curBeat", 4))
                    for n in re.findall(rf"\b{word}\b\s*[<>=]=?\s*(\d+)", self.source)]
        end = min(max(numbers + [256]) + 32, 20000)
        per_frame = "onUpdate" in functions and any("Strumline" in t for _, t in functions["onUpdate"])
        for step in range(end + 1):
            while self.pending:                        # onComplete / timers, at their exact beat
                item = min(self.pending, key=lambda p: p[0])
                if item[0] > step / 4 + 1e-6:
                    break
                self.pending.remove(item)
                self.beat = item[0]
                self.safe("callback", item[2])
            self.beat = step / 4
            conductor.songPosition = step * 15000 / self.bpm
            if step == 0:
                call("onSongStart", Obj(cancel=nothing))
            if step % 4 == 0:
                call("onBeatHit", Obj(beat=step // 4, step=step))
            call("onStepHit", Obj(step=step, beat=step // 4))
            if per_frame:
                call("onUpdate", Obj(elapsed=15 / self.bpm))
        return self.tl, self.warnings

# ---------------------------------------------------------------- Codename XML

def convert_xml(path):
    root = ET.parse(path).getroot()
    if root.tag != "Modchart":
        raise ValueError("not a <Modchart> XML")
    tl = Timeline()
    shaders = Shaders(tl)
    for s in root.iter("Shader"):
        shaders.kind[s.get("name")] = s.get("shader", "")
    mods = {m.get("name"): m for m in root.iter("Modifier")}
    skipped = set()

    def modifier(ev):
        m = mods.get(ev.get("name"))
        if m is None:
            return None
        kind, prop = m.get("modifier"), ev.get("property", "value")
        col = int(num(m.get("strumID", -1), -1))
        suffix = str(col % 4) if col >= 0 else ""
        rad = math.radians
        table = {
            "alpha": ("alpha", lambda v: clamp(1 - v, 0, 1), 1),
            "x": ("movex", lambda v: v / 2, 0),
            "y": ("movey", lambda v: -v / 2, 0),
            "z": ("transformz", lambda v: clamp(-v / 500, -1, 3), 0),
            "angleZ": ("confusion", lambda v: v, 0),
            "angleX": ("centerrotatex", rad, 0),
            "angleY": ("centerrotatey", rad, 0),
            "flip": ("flip", lambda v: v, 0),
            "invert": ("invert", lambda v: v, 0),
            "reverse": ("reverse", lambda v: v, 0),
            "drunk": ("drunk", lambda v: v, 0),
            "tipsy": ("tipsy", lambda v: v, 0),
            "beatx": ("beat", lambda v: v, 0),
            "scaleX": ("scalex", lambda v: v, 1),
            "scaleY": ("scaley", lambda v: v, 1),
        }
        if kind == "strumLineRotate":
            if prop not in ("x", "y", "z"):
                return None
            mod, conv, default = "centerrotate" + prop, rad, 0
        elif kind in table:
            mod, conv, default = table[kind]
        else:
            skipped.add(kind)
            return None
        if suffix:
            mod = f"transform{suffix}z" if mod == "transformz" else mod + suffix
        side = {"-1": 0, "0": 1, "1": 2}.get(m.get("strumLineID", "-1"), 0)
        return mod, conv, default, side

    events = sorted(root.iter("Event"), key=lambda e: num(e.get("step")))
    for ev in events:
        beat, length = num(ev.get("step")) / 4, num(ev.get("time")) / 4
        ease, kind = ease_name(ev.get("ease")), ev.get("type", "")
        value, start = num(ev.get("value")), ev.get("startValue")
        if "Shader" in kind:
            shaders.set(beat, length, ease, ev.get("name"), ev.get("property"), value,
                        None if start is None else num(start))
        elif "Modifier" in kind:
            info = modifier(ev)
            if info:
                mod, conv, default, side = info
                tl.set(beat, length, ease, mod, conv(value), side,
                       start=None if start is None or length == 0 else conv(num(start)),
                       default=default)
        else:
            tl.event(beat, kind or ev.get("name", "event"), ev.get("value"))
    return tl, [f"unsupported modifiers skipped: {', '.join(sorted(skipped))}"] if skipped else []

# ---------------------------------------------------------------- main

def ask_bpm(name):
    while True:
        try:
            text = input(f"BPM for {name} [Enter = {DEFAULT_BPM:g}]: ").strip()
        except EOFError:
            return DEFAULT_BPM
        if not text:
            return DEFAULT_BPM
        bpm = num(text.replace(",", "."))
        if bpm > 0:
            return bpm
        print("  Please type a number above 0, like 180 or 172.5")

def keep_visible(tl, name):
    """--visible=CHART:FROM-TO drops note fades in that beat range (only for that chart)."""
    for arg in sys.argv[1:]:
        m = re.match(r"--visible=(.+):([\d.]+)-([\d.]+)$", arg)
        if m and m[1].lower() == name.lower():
            a, b = float(m[2]), float(m[3])
            tl.events = [e for e in tl.events
                         if not (e[3].startswith("alpha") and a <= e[0] < b and float(e[4]) < 1)]

def main():
    folder = Path(__file__).resolve().parent
    out = folder / "convertedmodcharts"
    out.mkdir(exist_ok=True)
    files = sorted(p for p in folder.iterdir() if p.suffix.lower() in (".lua", ".hx", ".hxc", ".xml"))
    if not files:
        print(f"No .lua / .hx / .hxc / .xml files in {folder}")
    used = set()
    for path in files:
        bpm = ask_bpm(path.name)
        try:
            ext = path.suffix.lower()
            if ext == ".xml":
                tl, warnings = convert_xml(path)
            else:
                source = path.read_text(encoding="utf-8-sig", errors="replace").replace("\r", "")
                if ext in (".hx", ".hxc") and "modManager" in source:
                    tl, warnings = ModManagerChart(source, bpm, ask_choices(source)).run()
                elif ext == ".hxc" or (ext == ".hx" and re.search(r"(player|opponent)Strumline", source)):
                    tl, warnings = VSliceChart(source, bpm).run()
                elif ext == ".hx":
                    tl, warnings = convert_hx(source, bpm)
                else:
                    chart = LuaChart(source, bpm)
                    chart.run()
                    tl, warnings = chart.tl, chart.warnings
            keep_visible(tl, path.stem)
            text = tl.render()
            name = path.stem if path.stem.lower() not in used else f"{path.stem}_{ext[1:]}"
            used.add(path.stem.lower())
            (out / f"{name}.txt").write_text(text, encoding="utf-8")
            count = text.count(";") + 1 if text else 0
            print(f"[{'OK' if count else 'EMPTY'}] {path.name}: {count} event lines")
            for w in warnings[:6]:
                print(f"      warning: {w}")
        except Exception as e:                       # one bad chart must not stop the rest
            print(f"[FAILED] {path.name}: {e}")
            if "--debug" in sys.argv:
                traceback.print_exc()

if __name__ == "__main__":
    main()

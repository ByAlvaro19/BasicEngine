// Turns an exported project.json into one without the stretch extension.
(() => {
  const STRETCHED = ["Notes//StrumNotes", "Notes//ChartNotes"];
  const PLAYER = "Game//SongPlayer";
  const isStretch = block => !Array.isArray(block) && /stretch/i.test(block.opcode.split("_")[0]);

  // Takes a block and everything plugged into it out of the sprite (not the blocks below it).
  const drop = (blocks, id) => {
    const block = blocks[id];
    if (!block) return;
    delete blocks[id];
    for (const input of Object.values(block.inputs || {})) {
      for (const value of input.slice(1)) {
        if (typeof value !== "string") continue;
        for (let child = value; child;) {
          const next = blocks[child]?.next;
          drop(blocks, child);
          child = next;
        }
      }
    }
  };

  const removeBlocks = (blocks, unwanted) => {
    for (const id of Object.keys(blocks)) {
      const block = blocks[id];
      if (!block || block.shadow || !unwanted(block)) continue;
      const parent = blocks[block.parent];
      const next = blocks[block.next];
      if (next) {
        next.parent = block.parent;
        if (!parent) Object.assign(next, {topLevel: true, x: block.x || 0, y: block.y || 0});
      }
      if (parent) {
        if (parent.next === id) parent.next = block.next;
        for (const [name, input] of Object.entries(parent.inputs)) {
          const at = input.indexOf(id, 1);
          if (at === -1) continue;
          if (name.startsWith("SUBSTACK")) {
            if (block.next) input[at] = block.next;
            else delete parent.inputs[name];
          } else if (name === "CONDITION" || name.startsWith("OPERAND")) {
            delete parent.inputs[name];
          } else {
            // A reporter: the input goes back to what was typed underneath it.
            parent.inputs[name] = [1, input[2] ?? [10, "0"]];
          }
        }
      }
      drop(blocks, id);
    }
  };

  // Sound Expanded: its "play" blocks become Scratch's own (no looping or start time), the rest go.
  const SOUND = "lmsSoundExpanded_";
  const PLAY = {startLooping: "sound_play", startLoopingBegin: "sound_play", startLoopingBeginEnd: "sound_play",
    playSoundAt: "sound_play", playSoundTo: "sound_play",
    playSoundAtAndWait: "sound_playuntildone", playSoundToAndWait: "sound_playuntildone"};
  const isSound = block => !Array.isArray(block) && block.opcode.startsWith(SOUND);

  const replaceSounds = blocks => {
    for (const [id, block] of Object.entries(blocks)) {
      if (!blocks[id] || !isSound(block) || !PLAY[block.opcode.slice(SOUND.length)]) continue;
      const {SOUND: plugged, ...others} = block.inputs;
      for (const input of Object.values(others)) {
        for (const child of input.slice(1)) if (typeof child === "string") drop(blocks, child);
      }
      // The sound menu under the input, or a new one showing what the block had picked.
      let menu = plugged?.slice(1).find(v => typeof v === "string" && blocks[v]?.shadow);
      const picked = (menu ? Object.values(blocks[menu].fields)[0] : block.fields.SOUND)?.[0] ?? "";
      if (!menu) menu = `${id}_menu`;
      blocks[menu] = {opcode: "sound_sounds_menu", next: null, parent: id, inputs: {},
        fields: {SOUND_MENU: [picked, null]}, shadow: true, topLevel: false};
      const reporter = plugged?.[1] !== menu && plugged?.[0] !== 1 ? plugged?.[1] : null;
      block.opcode = PLAY[block.opcode.slice(SOUND.length)];
      block.inputs = {SOUND_MENU: reporter ? [3, reporter, menu] : [1, menu]};
      block.fields = {};
      delete block.mutation;
    }
    removeBlocks(blocks, isSound);
  };

  // Gives the player the new blocks, pointing at this project's variables, lists and messages by name.
  const replacePlayer = (project, player, source) => {
    const stage = project.targets.find(t => t.isStage);
    const nameOf = value => Array.isArray(value) ? value[0] : value;
    const ids = (kind, name) => {
      for (const target of [player, stage]) {
        const found = Object.entries(target[kind] || {}).find(([, value]) => nameOf(value) === name);
        if (found) return found[0];
      }
    };
    const resolve = (kind, name, id) => {
      const found = ids(kind, name);
      if (found) return found;
      const own = source[kind][id];
      const target = own && kind !== "broadcasts" ? player : stage;
      (target[kind] ||= {})[id] = own || (kind === "broadcasts" ? name : [name, kind === "lists" ? [] : 0]);
      return id;
    };
    const kinds = {VARIABLE: "variables", LIST: "lists", BROADCAST_OPTION: "broadcasts"};
    const codes = {11: "broadcasts", 12: "variables", 13: "lists"};
    const remap = value => {
      if (!value || typeof value !== "object") return;
      if (Array.isArray(value) && codes[value[0]] && typeof value[2] === "string") {
        value[2] = resolve(codes[value[0]], value[1], value[2]);
        return;
      }
      for (const [key, child] of Object.entries(value)) {
        if (kinds[key] && Array.isArray(child) && typeof child[1] === "string") {
          child[1] = resolve(kinds[key], child[0], child[1]);
        } else remap(child);
      }
    };
    const copy = JSON.parse(JSON.stringify(source));
    remap(copy.blocks);
    player.blocks = copy.blocks;
    player.comments = copy.comments;
  };

  // Returns the custom extensions the project still needs afterwards.
  const makeVanilla = (project, source) => {
    const find = name => {
      const target = project.targets.find(t => !t.isStage && t.name === name);
      if (!target) throw new Error(`The project has no "${name}" sprite.`);
      return target;
    };
    for (const name of STRETCHED) removeBlocks(find(name).blocks, isStretch);
    replacePlayer(project, find(PLAYER), source);
    const sounds = [];
    for (const target of project.targets) {
      if (!Object.values(target.blocks).some(isSound)) continue;
      replaceSounds(target.blocks);
      sounds.push(target.name);
    }
    project.monitors = (project.monitors || []).filter(m => !/^lmsSoundExpanded_|^stretch/i.test(m.opcode));
    const used = new Set(project.targets.flatMap(t => Object.values(t.blocks))
      .filter(b => !Array.isArray(b)).map(b => b.opcode.split("_")[0]));
    project.extensions = (project.extensions || []).filter(
      id => !/stretch|^lmsSoundExpanded$/i.test(id) || used.has(id));
    for (const id of Object.keys(project.extensionURLs || {})) {
      if (!project.extensions.includes(id)) delete project.extensionURLs[id];
    }
    const left = Object.keys(project.extensionURLs || {});
    left.soundSprites = sounds;
    return left;
  };

  // Ids of every variable, list and message the blocks mention.
  const references = (value, found) => {
    if (!value || typeof value !== "object") return found;
    if (Array.isArray(value) && [11, 12, 13].includes(value[0]) && typeof value[2] === "string") found.add(value[2]);
    for (const [key, child] of Object.entries(value)) {
      if (["VARIABLE", "LIST", "BROADCAST_OPTION"].includes(key) && Array.isArray(child)) found.add(child[1]);
      else references(child, found);
    }
    return found;
  };
  const extensionsOf = targets => new Set(targets.flatMap(t => Object.values(t.blocks))
    .filter(b => !Array.isArray(b)).map(b => b.opcode.split("_")[0]));

  // Deletes a sprite along with everything on the Stage that only it used. Data the porters write to stays.
  const KEEP = /^(☁|⚙️Port|🏗|📊|📰|🗨|🎼)/;
  const removeSprite = (project, name) => {
    const gone = project.targets.filter(t => !t.isStage && t.name === name);
    project.targets = project.targets.filter(t => !gone.includes(t));
    const theirs = references(gone.map(t => t.blocks), new Set());
    const ours = references(project.targets.map(t => t.blocks), new Set());
    // "(variable) of (Stage)" reads by name, not by id.
    const byName = new Set(project.targets.flatMap(t => Object.values(t.blocks))
      .filter(b => b.opcode === "sensing_of").map(b => b.fields.PROPERTY[0]));
    const stage = project.targets.find(t => t.isStage);
    const deleted = new Set();
    for (const kind of ["variables", "lists", "broadcasts"]) {
      for (const [id, value] of Object.entries(stage[kind] || {})) {
        const label = Array.isArray(value) ? value[0] : value;
        if (theirs.has(id) && !ours.has(id) && !byName.has(label) && !KEEP.test(label)) {
          delete stage[kind][id];
          deleted.add(id);
        }
      }
    }
    project.monitors = (project.monitors || []).filter(m => m.spriteName !== name && !deleted.has(m.id));
    const stillUsed = extensionsOf(project.targets);
    const theirExtensions = extensionsOf(gone);
    project.extensions = (project.extensions || []).filter(id => !theirExtensions.has(id) || stillUsed.has(id));
    for (const id of Object.keys(project.extensionURLs || {})) {
      if (!project.extensions.includes(id)) delete project.extensionURLs[id];
    }
    return gone;
  };

  makeVanilla.removeSprite = removeSprite;
  if (typeof module !== "undefined") module.exports = makeVanilla;
  else window.makeVanilla = makeVanilla;
})();

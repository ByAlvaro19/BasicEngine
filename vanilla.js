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

  const removeStretch = blocks => {
    for (const id of Object.keys(blocks)) {
      const block = blocks[id];
      if (!block || !isStretch(block)) continue;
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
          } else {
            // A reporter: the input goes back to what was typed underneath it.
            parent.inputs[name] = [1, input[2] ?? [10, "0"]];
          }
        }
      }
      drop(blocks, id);
    }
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
    for (const name of STRETCHED) removeStretch(find(name).blocks);
    replacePlayer(project, find(PLAYER), source);
    const used = new Set(project.targets.flatMap(t => Object.values(t.blocks))
      .filter(b => !Array.isArray(b)).map(b => b.opcode.split("_")[0]));
    project.extensions = (project.extensions || []).filter(id => !/stretch/i.test(id) || used.has(id));
    for (const id of Object.keys(project.extensionURLs || {})) {
      if (!project.extensions.includes(id)) delete project.extensionURLs[id];
    }
    return Object.keys(project.extensionURLs || {});
  };

  if (typeof module !== "undefined") module.exports = makeVanilla;
  else window.makeVanilla = makeVanilla;
})();

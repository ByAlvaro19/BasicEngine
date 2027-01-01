(() => {
  // Sprite left out of exports. The name must match exactly.
  const EDITOR_SPRITE = "Debug//Editors";

  const bar = document.createElement("div");
  bar.id = "tools";
  document.body.appendChild(bar);

  const addButton = (label, onClick, className = "") => {
    const button = document.createElement("button");
    button.textContent = label;
    button.className = className;
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        await onClick();
      } catch (error) {
        console.error(error);
        alert(`${label} failed: ${error.message}`);
      }
      button.disabled = false;
    });
    bar.appendChild(button);
    return button;
  };

  const getVM = () => {
    if (!window.vm || !window.vm.runtime.targets.length) {
      throw new Error("The project is still loading.");
    }
    return window.vm;
  };

  const download = (blob, name) => {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = name;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 10000);
  };

  const crcTable = Array.from({length: 256}, (_, n) => {
    for (let k = 0; k < 8; k++) n = n & 1 ? 0xedb88320 ^ (n >>> 1) : n >>> 1;
    return n >>> 0;
  });
  const crc32 = data => {
    let c = 0xffffffff;
    for (const byte of data) c = crcTable[(c ^ byte) & 255] ^ (c >>> 8);
    return (c ^ 0xffffffff) >>> 0;
  };

  // Minimal zip writer (an .sb3 is a zip file).
  const zip = async files => {
    const parts = [];
    const directory = [];
    let offset = 0;
    const canCompress = typeof CompressionStream !== "undefined";
    for (const [name, data] of Object.entries(files)) {
      const nameBytes = new TextEncoder().encode(name);
      const body = canCompress
        ? new Uint8Array(await new Response(new Blob([data]).stream()
          .pipeThrough(new CompressionStream("deflate-raw"))).arrayBuffer())
        : data;
      // version, flags, method, time, date, crc, sizes, name length, extra length
      const info = new DataView(new ArrayBuffer(26));
      info.setUint16(0, 20, true);
      info.setUint16(2, 0x800, true);
      info.setUint16(4, canCompress ? 8 : 0, true);
      info.setUint16(8, 0x21, true);
      info.setUint32(10, crc32(data), true);
      info.setUint32(14, body.length, true);
      info.setUint32(18, data.length, true);
      info.setUint16(22, nameBytes.length, true);
      parts.push(new Uint8Array([80, 75, 3, 4]), info, nameBytes, body);

      const tail = new DataView(new ArrayBuffer(14));
      tail.setUint32(10, offset, true);
      directory.push(new Uint8Array([80, 75, 1, 2, 20, 0]), info, tail, nameBytes);
      offset += 30 + nameBytes.length + body.length;
    }
    const size = directory.reduce((sum, part) => sum + part.byteLength, 0);
    const count = Object.keys(files).length;
    const end = new DataView(new ArrayBuffer(22));
    end.setUint32(0, 0x06054b50, true);
    end.setUint16(8, count, true);
    end.setUint16(10, count, true);
    end.setUint32(12, size, true);
    end.setUint32(16, offset, true);
    return new Blob([...parts, ...directory, end], {type: "application/x.scratch.sb3"});
  };

  const assetNames = targets => targets.flatMap(
    target => [...target.costumes, ...target.sounds].map(asset => asset.md5ext)
  );

  // Both views are the same page and the same running project, so switching keeps all changes.
  let store;
  const findStore = () => {
    const root = document.getElementById("app");
    const key = root && Object.keys(root).find(k => k.startsWith("__reactContainer"));
    const queue = key ? [root[key]] : [];
    for (let i = 0; i < queue.length && i < 5000; i++) {
      const fiber = queue[i];
      if (!fiber) continue;
      if (fiber.memoizedProps?.store?.dispatch) return fiber.memoizedProps.store;
      queue.push(fiber.child, fiber.sibling, fiber.stateNode?.current);
    }
  };

  const show = view => {
    // The class is set first because the stage size is worked out from it.
    document.documentElement.classList.remove("view-project", "view-editor");
    document.documentElement.classList.add(`view-${view}`);
    store.dispatch({type: "scratch-gui/mode/SET_PLAYER", isPlayerOnly: view === "project"});
    requestAnimationFrame(() => window.dispatchEvent(new Event("resize")));
  };

  const seeInside = document.createElement("button");
  seeInside.id = "see-inside";
  seeInside.textContent = "See inside";
  seeInside.addEventListener("click", () => show("editor"));

  // The credits footer, moved off the page into a button so the page never scrolls.
  const about = document.createElement("button");
  about.id = "about";
  // Drawn, not a text symbol, so it sits dead centre in every font.
  about.innerHTML = '<svg width="18" height="18" viewBox="0 0 18 18" fill="none" stroke="currentColor" stroke-width="1.5">' +
    '<circle cx="9" cy="9" r="7.5"/><path d="M9 8v5M9 5v1.5"/></svg>';
  about.title = "About and credits";
  about.addEventListener("click", () => document.documentElement.classList.toggle("show-about"));

  // Grey until the project and all of its assets have loaded.
  const checkLoaded = () => {
    seeInside.disabled = !window.vm?.runtime.targets.length || window.assetState.pending > 0;
  };
  checkLoaded();
  setInterval(checkLoaded, 250);

  const placeSeeInside = () => {
    store = store || findStore();
    const mode = store?.getState().scratchGui.mode;
    const row = document.querySelector(
      '[class*="stage-header_stage-size-row"], [class*="stage-header_fullscreen-buttons-row"]');
    if (mode?.isPlayerOnly && !mode.isFullScreen && row) {
      if (row.firstChild !== seeInside) row.prepend(seeInside);
      if (seeInside.nextSibling !== about) seeInside.after(about);
    } else if (seeInside.isConnected) {
      seeInside.remove();
      about.remove();
    }
  };
  new MutationObserver(placeSeeInside).observe(document.body, {childList: true, subtree: true});

  addButton("← Exit editor", () => show("project"), "exit");

  const readEditorSprite = async () => {
    const response = await fetch(editorFile, {cache: "no-store"});
    if (!response.ok) throw new Error(`${editorFile}: status ${response.status}`);
    return response.arrayBuffer();
  };

  const hasEditors = vm => vm.runtime.targets.some(
    target => target.isOriginal && !target.isStage && target.getName() === EDITOR_SPRITE
  );

  const addEditors = addButton("Add editors", async () => {
    const sprite = await readEditorSprite();
    const vm = getVM();
    if (!hasEditors(vm)) await vm.addSprite(sprite);
    addEditors.hidden = true;
  });
  addEditors.hidden = true;
  // The button only shows while there is an editors.sprite3 to add.
  let editorFile = "";
  (async () => {
    for (const name of ["Debug__Editors.sprite3", "editors.sprite3"]) {
      const response = await fetch(name, {method: "HEAD", cache: "no-store"}).catch(() => null);
      if (response?.ok) {
        editorFile = name;
        break;
      }
    }
  })();
  // Sprites can be added, deleted or renamed at any time, so keep checking.
  setInterval(() => {
    const vm = window.vm;
    addEditors.hidden = !editorFile || !vm || !vm.runtime.targets.length || hasEditors(vm);
  }, 500);

  // "yes", "no", or "" when the window is closed, which cancels the export.
  const askExport = question => new Promise(resolve => {
    const box = document.createElement("dialog");
    box.id = "port-ask";
    box.innerHTML = '<p></p><form method="dialog" class="actions">' +
      '<button value="">Cancel</button><button value="no">No</button><button value="yes">Yes</button></form>';
    box.querySelector("p").textContent = question;
    box.addEventListener("close", () => {
      box.remove();
      resolve(box.returnValue);
    });
    document.body.appendChild(box);
    box.showModal();
  });

  const notice = message => {
    const box = document.createElement("dialog");
    box.id = "port-ask";
    box.innerHTML = '<p></p><form method="dialog" class="actions"><button>OK</button></form>';
    box.querySelector("p").textContent = message;
    box.addEventListener("close", () => box.remove());
    document.body.appendChild(box);
    box.showModal();
  };

  // Reads project.json out of an .sb3 (a zip) without loading the project. null if it is not one.
  const readProjectJson = async buffer => {
    try {
      const view = new DataView(buffer);
      let end = buffer.byteLength - 22;
      while (view.getUint32(end, true) !== 0x06054b50) end--;
      let entry = view.getUint32(end + 16, true);
      for (let i = view.getUint16(end + 10, true); i > 0; i--) {
        const length = view.getUint16(entry + 28, true);
        if (new TextDecoder().decode(new Uint8Array(buffer, entry + 46, length)) === "project.json") {
          const local = view.getUint32(entry + 42, true);
          const start = local + 30 + view.getUint16(local + 26, true) + view.getUint16(local + 28, true);
          let data = new Blob([new Uint8Array(buffer, start, view.getUint32(entry + 20, true))]);
          if (view.getUint16(entry + 10, true) === 8) {
            data = await new Response(data.stream().pipeThrough(new DecompressionStream("deflate-raw"))).blob();
          }
          return JSON.parse(await data.text());
        }
        entry += 46 + length + view.getUint16(entry + 30, true) + view.getUint16(entry + 32, true);
      }
    } catch (error) {
      console.error(error);
    }
    return null;
  };

  const picker = document.createElement("input");
  picker.type = "file";
  picker.accept = ".sb3";
  picker.addEventListener("change", async () => {
    const file = picker.files[0];
    picker.value = "";
    if (!file) return;
    try {
      const buffer = await file.arrayBuffer();
      const project = await readProjectJson(buffer);
      const has = name => project?.targets?.some(t => !t.isStage && t.name === name);
      if (!has("Notes//StrumNotes") || !has("Notes//ChartNotes")) return notice("This is not a Basic Engine project!");
      const vm = getVM();
      vm.stopAll();
      await vm.loadProject(buffer);
      window.assetState.failed.length = 0;
      vm.runtime.renderer.draw();
    } catch (error) {
      console.error(error);
      notice(`Import failed: ${error.message || error}`);
    }
  });
  addButton("Import sb3", () => {
    if (window.assetState.pending) throw new Error("Assets are still loading.");
    picker.click();
  });

  addButton("Export sb3", async () => {
    const {pending, failed} = window.assetState;
    if (pending) throw new Error("Assets are still loading.");
    if (failed.length) throw new Error(`${failed.length} asset(s) did not load, so the export would lose them.`);
    const extensions = await askExport("Export with custom extensions?");
    if (!extensions) return;
    // This works on a copy, so the sprite stays in the editor.
    const files = getVM().saveProjectSb3DontZip();
    const project = JSON.parse(new TextDecoder().decode(files["project.json"]));
    if (project.targets.some(target => !target.isStage && target.name === EDITOR_SPRITE)) {
      const editors = await askExport(`Delete the ${EDITOR_SPRITE} sprite?` +
        (extensions === "no" ? " (for vanilla Scratch)" : ""));
      if (!editors) return;
      if (editors === "yes") {
        const removed = window.makeVanilla.removeSprite(project, EDITOR_SPRITE);
        const stillUsed = new Set(assetNames(project.targets));
        for (const name of assetNames(removed)) {
          if (!stillUsed.has(name)) delete files[name];
        }
      }
    }
    let left = [];
    if (extensions === "no") {
      const response = await fetch("songplayer-vanilla.json", {cache: "no-store"});
      if (!response.ok) throw new Error(`songplayer-vanilla.json: status ${response.status}`);
      left = window.makeVanilla(project, await response.json());
    }
    files["project.json"] = new TextEncoder().encode(JSON.stringify(project));
    download(await zip(files), "project.sb3");
    if (left.soundSprites?.length) {
      notice(`Sound Expanded blocks were swapped or removed in: ${left.soundSprites.join(", ")}. Check their sounds.`);
    }
    if (left.length) notice(`Exported, but other sprites still use these extensions: ${left.join(", ")}`);
  });

  addButton("Port", () => window.openPortWindow());

  // Turns our pause icon blue while the project is paused.
  setInterval(() => {
    document.documentElement.classList.toggle("paused", !!window.vm?.runtime.ioDevices.clock._paused);
  }, 100);
})();

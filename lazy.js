// Fast loading: project.json loads with tiny stand-ins, then the files in assets/ are swapped in.
// Without a project.json, project.sb3 loads as before.
(() => {
  const realFetch = window.fetch.bind(window);
  let lazy = false;
  window.fetch = async (url, options) => {
    if (url !== "project.sb3") return realFetch(url, options);
    const tried = [];
    for (const path of ["project.json", "assets/project.json"]) {
      const response = await realFetch(path, {cache: "no-store"}).catch(() => null);
      if (response?.ok) {
        lazy = true;
        return response;
      }
      tried.push(`${new URL(path, location.href).href} (${response ? response.status : "no answer"})`);
    }
    const sb3 = await realFetch(url, options).catch(() => null);
    if (sb3?.ok) return sb3;
    tried.push(`${new URL(url, location.href).href} (${sb3 ? sb3.status : "no answer"})`);
    throw new Error(`No project found. Looked for:\n${tried.join("\n")}`);
  };

  // Export reads this, so stand-ins are never saved into a project.
  const state = window.assetState = {pending: 0, failed: []};

  const text = string => new TextEncoder().encode(string);
  const bytes = base64 => Uint8Array.from(atob(base64), c => c.charCodeAt(0));
  const BLANK = {
    png: bytes("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="),
    svg: text('<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"></svg>'),
    wav: bytes("UklGRiYAAABXQVZFZm10IBAAAAABAAEAIlYAAESsAAACABAAZGF0YQIAAAAAAA==")
  };

  const download = async name => {
    for (let attempt = 1; ; attempt++) {
      try {
        const response = await realFetch(`assets/${name}`);
        if (!response.ok) throw new Error(`status ${response.status}`);
        return new Uint8Array(await response.arrayBuffer());
      } catch (error) {
        if (attempt === 3) throw error;
        await new Promise(resolve => setTimeout(resolve, 1000 * attempt));
      }
    }
  };

  const swapCostume = async (vm, costume, saved, asset) => {
    const {renderer} = vm.runtime;
    const resolution = saved.bitmapResolution || 1;
    const center = [saved.rotationCenterX, saved.rotationCenterY];
    Object.assign(costume, {asset, assetId: saved.assetId, md5: saved.md5ext, dataFormat: saved.dataFormat,
      rotationCenterX: center[0], rotationCenterY: center[1]});
    if (saved.dataFormat === "svg") {
      renderer.updateSVGSkin(costume.skinId, new TextDecoder().decode(asset.data), center);
      costume.size = renderer.getSkinSize(costume.skinId);
    } else {
      const picture = await createImageBitmap(new Blob([asset.data]));
      const canvas = document.createElement("canvas");
      canvas.width = picture.width;
      canvas.height = picture.height;
      canvas.getContext("2d").drawImage(picture, 0, 0);
      costume.bitmapResolution = resolution;
      renderer.updateBitmapSkin(costume.skinId, canvas, resolution, center.map(n => n / resolution));
      costume.size = renderer.getSkinSize(costume.skinId).map(n => n * resolution);
    }
  };

  const swapSound = async (vm, target, sound, saved, asset) => {
    const player = await vm.runtime.audioEngine.decodeSoundPlayer({data: asset.data.slice()});
    target.sprite.soundBank.addSoundPlayer(player);
    Object.assign(sound, {asset, assetId: saved.assetId, md5: saved.md5ext, dataFormat: saved.dataFormat,
      rate: saved.rate, sampleCount: saved.sampleCount, soundId: player.id});
  };

  // The project cannot start until these have loaded, one after the other. null is the backdrops.
  const FIRST = [null, "Menu//IntroMenu", "Menu//Text", "Menu//Menu", "Game//Characters"];
  const LAST = "Debug//Editors"; // loads after everything else

  // Resolves once the FIRST sprites are ready; the rest carries on in the background.
  const fill = async (vm, project, started) => {
    const {storage} = vm.runtime;
    const jobs = new Map(); // file name -> everything that uses it
    const queue = (name, group, order, sound, owner, apply) => {
      const priority = group * 10 + order;
      if (!jobs.has(name)) jobs.set(name, {name, group, priority, sound, owner, uses: []});
      const job = jobs.get(name);
      job.priority = Math.min(job.priority, priority);
      job.group = Math.min(job.group, group);
      job.uses.push(apply);
    };
    for (const saved of project.targets) {
      const target = vm.runtime.targets.find(
        t => t.isOriginal && t.isStage === saved.isStage && (saved.isStage || t.getName() === saved.name));
      if (!target) continue;
      let group = FIRST.indexOf(saved.isStage ? null : saved.name);
      if (group === -1) group = !saved.isStage && saved.name === LAST ? FIRST.length + 1 : FIRST.length;
      saved.costumes.forEach((data, i) => {
        const costume = target.sprite.costumes[i];
        // What is on screen comes first.
        queue(data.md5ext, group, i === saved.currentCostume && saved.visible !== false ? 0 : 2, false, saved.name, asset =>
          swapCostume(vm, costume, data, asset));
      });
      saved.sounds.forEach((data, i) => {
        const sound = target.sprite.sounds[i];
        queue(data.md5ext, group, 1, true, saved.name, asset => swapSound(vm, target, sound, data, asset));
      });
    }

    const list = [...jobs.values()].sort((a, b) => a.priority - b.priority);
    state.pending = list.length;
    const label = document.body.appendChild(document.createElement("div"));
    label.id = "asset-progress";
    let done = 0;
    const worker = async batch => {
      while (batch.length) {
        const job = batch.shift();
        label.textContent = `Loading ${job.owner} ${job.sound ? "sounds" : "costumes"} (${done}/${list.length})`;
        try {
          const [assetId, format] = job.name.split(".");
          const type = format === "svg" ? storage.AssetType.ImageVector
            : job.sound ? storage.AssetType.Sound : storage.AssetType.ImageBitmap;
          const asset = storage.createAsset(type, format, await download(job.name), assetId, false);
          for (const apply of job.uses) await apply(asset);
        } catch (error) {
          console.error(job.name, error);
          state.failed.push(job.name);
        }
        state.pending--;
        done++;
        // Before the green flag nothing else redraws the stage.
        if (job.priority % 10 === 0 || done % 25 === 0 || !batch.length) vm.runtime.renderer.draw();
        if (done % 25 === 0) vm.emitTargetsUpdate(false);
      }
    };
    for (let group = 0; group <= FIRST.length + 1; group++) {
      if (group === FIRST.length) started();
      const batch = list.filter(job => job.group === group);
      await Promise.all(Array.from({length: 8}, () => worker(batch)));
      vm.runtime.renderer.draw();
    }
    vm.emitTargetsUpdate(false);
    if (state.failed.length) label.textContent = `${state.failed.length} asset(s) missing from the assets folder`;
    else label.remove();
  };

  const patch = vm => {
    const load = vm.loadProject.bind(vm);
    vm.loadProject = async input => {
      if (!lazy) return load(input);
      lazy = false;
      const project = JSON.parse(typeof input === "string" ? input : new TextDecoder().decode(input));
      const {storage} = vm.runtime;
      const original = storage.load;
      storage.load = async (type, id, format) => {
        // Fonts are few and small, and text needs them: they load straight away.
        if (type === storage.AssetType.Font) {
          return storage.createAsset(type, format, await download(`${id}.${format}`), id, false);
        }
        const blank = BLANK[format] || (type === storage.AssetType.Sound ? BLANK.wav : BLANK.png);
        return storage.createAsset(type, format, blank, id, false);
      };
      state.pending = 1;
      try {
        await load(input);
      } finally {
        storage.load = original;
      }
      await new Promise((resolve, reject) => fill(vm, project, resolve).catch(reject));
    };
  };

  let vm;
  Object.defineProperty(window, "vm", {configurable: true, get: () => vm, set: value => {
    if (value && value !== vm) patch(value);
    vm = value;
  }});
})();

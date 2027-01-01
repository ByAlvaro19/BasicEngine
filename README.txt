TurboWarp local player + editor

GitHub Pages
1. Put your project in this folder and name it exactly project.sb3 (all lowercase).
2. Upload the CONTENTS of this folder to a repository, so index.html is at the top.
3. Repository Settings > Pages > Deploy from a branch > main, / (root) > Save.
4. Open https://YOURNAME.github.io/REPOSITORY/
The project loads automatically. To change it, replace project.sb3 in the repository.

Faster loading (instead of project.sb3): an .sb3 is a zip. Unzip it, put project.json next to index.html
and every other file (0a2319....png and so on) in a folder named assets. Delete project.sb3.
Or run: python split_sb3.py yourproject.sb3   (does the split and reports missing files)
The backdrops, Menu//IntroMenu, Menu//Text, Menu//Menu and Game//Characters load first (change the list at FIRST in lazy.js), then the project opens
and the other assets appear as they download, Debug//Editors last. Export works once they have all loaded.

See inside: button next to fullscreen. Exiting the editor keeps your changes until the page is reloaded. Tabs: Code, Costumes, Sounds. Add buttons are at the bottom of each list.
Folders: right-click a sprite, costume or sound > create folder.
Turbo mode: shift+click the green flag. 60 FPS: alt+click it.
Saving: Export sb3, then upload it to the repository as project.sb3.
Export sb3 leaves out the sprite named exactly Debug//Editors.
"Add editors" (shown when that sprite is missing) adds editors.sprite3. To update the editors,
replace editors.sprite3.
Dark mode with a blue accent is the default.
Reloading or closing the page loses edits, so export first.

Costume/sound libraries and extensions need an internet connection.
Source: https://github.com/TurboWarp/scratch-gui (GPL-3.0, see LICENSE.txt).
Changes made: loads project.sb3 on start; player page shows only the project;
editor menu bar replaced with Exit and Export buttons (custom.js, custom.css); project view fills the window (one condition
added in js/pentapod/3196.*.js).
Addons: set in addon-config.js (imported from turbowarp-addon-settings.json).

Port: converts V-Slice songs, stages, characters, weeks, noteskins or a whole mod using converters/*.py (needs internet the first time).
Upload the converters folder to GitHub too.

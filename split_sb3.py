# Splits an .sb3 into project.json and assets/ for fast loading.
# Usage (in the folder with index.html):  python split_sb3.py path/to/project.sb3
import json
import os
import sys
import zipfile

if len(sys.argv) != 2:
    sys.exit("Usage: python split_sb3.py path/to/project.sb3")

here = os.path.dirname(os.path.abspath(__file__))
assets = os.path.join(here, "assets")
os.makedirs(assets, exist_ok=True)

with zipfile.ZipFile(sys.argv[1]) as sb3:
    files = {os.path.basename(name): name for name in sb3.namelist() if not name.endswith("/")}
    project = sb3.read(files["project.json"])
    with open(os.path.join(here, "project.json"), "wb") as output:
        output.write(project)
    needed = {item["md5ext"] for target in json.loads(project)["targets"]
              for item in target["costumes"] + target["sounds"]}
    for name in needed & files.keys():
        with open(os.path.join(assets, name), "wb") as output:
            output.write(sb3.read(files[name]))

missing = sorted(needed - files.keys())
print(f"Wrote project.json and {len(needed) - len(missing)} of {len(needed)} assets.")
if missing:
    print("These are not inside the .sb3 itself:")
    print("\n".join(missing))

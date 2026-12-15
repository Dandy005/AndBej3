#!/usr/bin/env python3
import os, sys, zipfile, shutil, subprocess
from pathlib import Path
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "input"
WORK = ROOT / "work"
DIST = ROOT / "dist"
APK = Path(os.environ.get("INPUT_APK", INPUT / "original.apk"))
DATA = Path(os.environ.get("INPUT_DATA", INPUT / "files.zip"))
APKTOOL = os.environ.get("APKTOOL", "apktool")
ANDROID = "{http://schemas.android.com/apk/res/android}"

def run(args):
    print("+", " ".join(map(str, args)), flush=True)
    subprocess.run(list(map(str, args)), check=True)

def main():
    if not APK.is_file() or not DATA.is_file():
        raise SystemExit("Missing input/original.apk or input/files.zip")

    shutil.rmtree(WORK, ignore_errors=True)
    DIST.mkdir(exist_ok=True)
    decoded = WORK / "decoded"
    WORK.mkdir(parents=True)
    run([APKTOOL, " d", APK, "-o", decoded, "-f"]) if False else run([APKTOOL, "d", APK, "-o", decoded, "-f"])

    # Remove only the known artificial padding file, and only after checking its marker.
    padding = decoded / "assets/files/openmeastextlol.gif"
    if padding.is_file():
        with padding.open("rb") as f:
            marker = f.read(80)
        if marker.startswith(b"The google play protect bullshit"):
            print("Removing confirmed artificial padding asset:", padding)
            padding.unlink()
        else:
            print("Keeping padding-like asset: marker did not match")

    # Extract the game data archive and bundle main.pak as an APK asset.
    with zipfile.ZipFile(DATA) as z:
        candidates = [n for n in z.namelist() if n.replace("\\\\", "/").endswith("/main.pak") or n == "main.pak"]
        if not candidates:
            raise SystemExit("files.zip does not contain main.pak")
        chosen = candidates[0]
        pak_bytes = z.read(chosen)
    bundled = decoded / "assets/embedded-data"
    bundled.mkdir(parents=True, exist_ok=True)
    (bundled / "main.pak").write_bytes(pak_bytes)
    print(f"Bundled {len(pak_bytes)} bytes at assets/embedded-data/main.pak")

    # Make the Android app/activity resizable. This does not alter native rendering.
    manifest = decoded / "AndroidManifest.xml"
    tree = ET.parse(manifest)
    root = tree.getroot()
    app = root.find("application")
    if app is not None:
        app.set(ANDROID + "resizeableActivity", "true")
    for activity in root.iter():
        if activity.tag.endswith("activity") or activity.tag.endswith("activity-alias"):
            activity.attrib.pop(ANDROID + "screenOrientation", None)
    # Declare broad screen compatibility.
    supports = root.find("supports-screens")
    if supports is None:
        supports = ET.Element("supports-screens")
        # Insert before application (after uses-sdk/permissions is acceptable).
        idx = list(root).index(app) if app is not None else len(root)
        root.insert(idx, supports)
    for attr in ("smallScreens", "normalScreens", "largeScreens", "xlargeScreens", "anyDensity"):
        supports.set(ANDROID + attr, "true")
    tree.write(manifest, encoding="utf-8", xml_declaration=True)

    unsigned = DIST / "unsigned.apk"
    if unsigned.exists():
        unsigned.unlink()
    run([APKTOOL, "b", decoded, "-o", unsigned])
    print("Build complete:", unsigned)

if __name__ == "__main__":
    main()

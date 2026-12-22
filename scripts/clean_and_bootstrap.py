#!/usr/bin/env python3
"""Clean selected legacy SDKs from the supplied Bejeweled 3 APK and add a data bootstrap."""
from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ANDROID_NS = "http://schemas.android.com/apk/res/android"
ET.register_namespace("android", ANDROID_NS)
A = f"{{{ANDROID_NS}}}"

# Third-party SDK packages explicitly requested for removal, plus their
# app-specific bridge/UI classes under com.trans.
BANNED_RE = re.compile(
    r"L(?:com/flurry/|com/mobclick/|com/feedback/|net/youmi/|com/alipay/|com/nd/"
    r"|com/trans/(?:AlipayActivity(?:\\$|;)|NdPayActivity(?:\\$|;)"
    r"|NdView(?:\\$|;)|PayItemsAlipay(?:\\$|;)|PayItemsNd(?:\\$|;)))"
)

REMOVE_CLASS_PREFIXES = (
    "com/flurry/",
    "com/mobclick/",
    "com/feedback/",
    "net/youmi/",
    "com/alipay/",
    "com/nd/",
)
REMOVE_TRANS_CLASSES = (
    "AlipayActivity", "NdPayActivity", "NdView", "PayItemsAlipay", "PayItemsNd",
)


def descriptor_is_banned(text: str) -> bool:
    return bool(BANNED_RE.search(text))


def remove_smali_class(rel: str) -> bool:
    rel = rel.replace("\\", "/")
    if any(rel.startswith(prefix) for prefix in REMOVE_CLASS_PREFIXES):
        return True
    if rel.startswith("com/trans/"):
        name = rel.rsplit("/", 1)[-1]
        if name.endswith(".smali"):
            name = name[:-6]
        return any(name == base or name.startswith(base + "$") for base in REMOVE_TRANS_CLASSES)
    return False


def result_default(line: str) -> str:
    """Produce a safe zero value for a move-result after a removed SDK call."""
    m = re.match(r"(\s*)move-result(-object|-wide)?\s+(v\d+|p\d+)\s*$", line)
    if not m:
        return line
    indent, kind, reg = m.groups()
    if kind == "-wide":
        return f"{indent}const-wide/16 {reg}, 0"
    return f"{indent}const/4 {reg}, 0"


def rewrite_smali(text: str, where: str) -> tuple[str, int]:
    lines = text.splitlines()
    out: list[str] = []
    removed = 0
    i = 0
    in_method = False
    skip_method = False
    tainted: set[str] = set()
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        if stripped.startswith(".method "):
            in_method = True
            tainted = set()
            if descriptor_is_banned(line):
                skip_method = True
                removed += 1
                i += 1
                while i < len(lines) and lines[i].strip() != ".end method":
                    i += 1
                if i < len(lines):
                    i += 1
                continue
            skip_method = False
            out.append(line)
            i += 1
            continue
        if skip_method:
            if stripped == ".end method":
                skip_method = False
                in_method = False
            i += 1
            continue
        if stripped == ".end method":
            in_method = False
            tainted = set()
            out.append(line)
            i += 1
            continue

        # A field whose type depends on a deleted SDK cannot remain.
        if stripped.startswith(".field ") and descriptor_is_banned(line):
            removed += 1
            i += 1
            continue

        # Remove annotation blocks that reference an SDK-owned annotation/type.
        if stripped.startswith(".annotation "):
            j = i + 1
            block_has_banned = descriptor_is_banned(line)
            while j < len(lines) and lines[j].strip() != ".end annotation":
                block_has_banned = block_has_banned or descriptor_is_banned(lines[j])
                j += 1
            if block_has_banned:
                removed += 1
                i = min(j + 1, len(lines))
                continue

        # Drop SDK interface declarations from otherwise retained classes.
        if stripped.startswith(".implements ") and descriptor_is_banned(line):
            removed += 1
            i += 1
            continue

        # Catch declarations, debug locals/params, and type annotations can
        # retain references after the executable call has been removed.
        if (stripped.startswith(".catch ") or stripped.startswith(".local ")
                or stripped.startswith(".param ")) and descriptor_is_banned(line):
            removed += 1
            i += 1
            continue

        if in_method and tainted and stripped and not stripped.startswith(("#", ".")):
            # A null placeholder replaces a removed SDK allocation. Avoid passing
            # that null to unrelated Android APIs (for example addView(null)).
            regs = set(re.findall(r"(?<![A-Za-z0-9_])(?:v\d+|p\d+)(?![A-Za-z0-9_])", line))
            used_tainted = regs & tainted
            op = stripped.split(None, 1)[0]
            if used_tainted and op.startswith("invoke-"):
                out.append("    # removed operation that depended on a removed SDK object")
                i += 1
                while i < len(lines) and (not lines[i].strip() or lines[i].lstrip().startswith("#")):
                    out.append(lines[i])
                    i += 1
                if i < len(lines) and lines[i].strip().startswith("move-result"):
                    out.append(result_default(lines[i]))
                    i += 1
                continue
            if used_tainted and op.startswith("move-object"):
                m_move = re.match(r"move-object(?:/from16|/16)?\s+(v\d+|p\d+)\s*,\s*(v\d+|p\d+)", stripped)
                if m_move and m_move.group(2) in tainted:
                    dest = m_move.group(1)
                    out.append(f"    const/4 {dest}, 0")
                    tainted.add(dest)
                    i += 1
                    continue
            if used_tainted and (op.startswith(("iget", "sget", "aget", "array-length"))):
                m_dest = re.match(r"(?:iget|sget|aget|array-length)(?:-[\w]+)?\s+(v\d+|p\d+)", stripped)
                if m_dest:
                    dest = m_dest.group(1)
                    out.append(f"    const/4 {dest}, 0")
                    tainted.add(dest)
                i += 1
                continue
            if used_tainted and op.startswith(("iput", "sput", "aput", "monitor-enter", "monitor-exit")):
                i += 1
                continue
            if used_tainted and op.startswith("check-cast"):
                if descriptor_is_banned(line):
                    removed += 1
                    i += 1
                    continue
                out.append(line)
                i += 1
                continue
            if used_tainted and op.startswith(("if-", "return-object")):
                # The placeholder is already a verifier-safe null reference.
                out.append(line)
                i += 1
                continue

            # If a tainted register is overwritten by a new value, stop tracking it.
            if regs & tainted:
                m_dest = re.match(r"(?:move|const|new-instance|new-array|sget|iget|aget|array-length|instance-of|add|sub|mul|div|rem|and|or|xor|shl|shr|ushr)(?:-[\w]+)?\s+(v\d+|p\d+)", stripped)
                if m_dest and m_dest.group(1) in tainted and op not in {"move-object", "move-object/from16", "move-object/16"}:
                    tainted.discard(m_dest.group(1))

        if descriptor_is_banned(line):
            # Invoke instructions: delete the SDK call and convert an adjacent
            # move-result to null/zero so the remaining control flow verifies.
            if re.match(r"\s*invoke-[\w/-]+\s", line):
                removed += 1
                out.append("    # removed legacy SDK call")
                i += 1
                while i < len(lines) and (not lines[i].strip() or lines[i].lstrip().startswith("#")):
                    out.append(lines[i])
                    i += 1
                if i < len(lines) and lines[i].strip().startswith("move-result"):
                    out.append(result_default(lines[i]))
                    i += 1
                continue

            # Replace a deleted SDK allocation with a typed null placeholder;
            # dependent operations are then discarded by the taint pass above.
            m_new = re.match(r"(\s*)new-instance\s+(v\d+|p\d+)\s*,", line)
            if m_new:
                removed += 1
                dest = m_new.group(2)
                out.append(f"{m_new.group(1)}const/4 {dest}, 0")
                tainted.add(dest)
                i += 1
                continue
            if re.match(r"\s*check-cast\s", line):
                removed += 1
                i += 1
                continue

            m = re.match(r"(\s*)const-class\s+(v\d+|p\d+)\s*,", line)
            if m:
                removed += 1
                out.append(f"{m.group(1)}const/4 {m.group(2)}, 0")
                i += 1
                continue

            m = re.match(r"(\s*)instance-of\s+(v\d+|p\d+)\s*,", line)
            if m:
                removed += 1
                out.append(f"{m.group(1)}const/4 {m.group(2)}, 0")
                i += 1
                continue

            # Static/instance field reads become null/zero; writes disappear.
            m = re.match(r"(\s*)([is]get(?:-[\w]+)?)\s+(v\d+|p\d+)", line)
            if m:
                removed += 1
                opcode = m.group(2)
                const_op = "const-wide/16" if opcode.endswith("-wide") else "const/4"
                out.append(f"{m.group(1)}{const_op} {m.group(3)}, 0")
                i += 1
                continue
            if re.match(r"\s*[is]put(?:-[\w]+)?\s", line):
                removed += 1
                i += 1
                continue

            if re.match(r"\s*filled-new-array(?:/range)?\s", line):
                removed += 1
                i += 1
                if i < len(lines) and lines[i].strip().startswith("move-result"):
                    out.append(result_default(lines[i]))
                    i += 1
                continue

            # A class extending a removed SDK is not safely patchable.
            if stripped.startswith(".super "):
                raise RuntimeError(f"{where}: tried to remove a superclass; refusing unsafe build")

            # If a type reference remains in an unhandled instruction, fail
            # rather than silently ship a broken APK.
            if in_method:
                raise RuntimeError(f"{where}: unhandled SDK reference in smali: {stripped}")

        out.append(line)
        i += 1

    return "\n".join(out) + "\n", removed


def clean_smali(root: Path) -> int:
    removed_files = 0
    removed_refs = 0
    smali_roots = [p for p in root.iterdir() if p.is_dir() and p.name.startswith("smali")]
    for smali_root in smali_roots:
        for path in sorted(smali_root.rglob("*.smali")):
            rel = path.relative_to(smali_root).as_posix()
            if remove_smali_class(rel):
                path.unlink()
                removed_files += 1
                continue
            original = path.read_text(encoding="utf-8", errors="replace")
            changed, count = rewrite_smali(original, str(path))
            if changed != original:
                path.write_text(changed, encoding="utf-8")
            removed_refs += count

    # No hard class references to the deleted SDKs may remain in retained smali.
    leftovers = []
    for smali_root in smali_roots:
        for path in smali_root.rglob("*.smali"):
            data = path.read_text(encoding="utf-8", errors="replace")
            if descriptor_is_banned(data):
                leftovers.append(str(path))
    if leftovers:
        raise RuntimeError("SDK references remain after stripping: " + ", ".join(leftovers[:20]))
    return removed_files + removed_refs


def remove_manifest_entries(manifest: Path) -> None:
    tree = ET.parse(manifest)
    root = tree.getroot()
    app = root.find("application")
    if app is None:
        raise RuntimeError("AndroidManifest.xml has no <application>")

    # Install the bootstrap Application before the game's Activity loads native code.
    app.set(A + "name", "com.trans.bej3bootstrap.EmbeddedPakApplication")

    remove_component_names = (
        "net.youmi.android.AdActivity",
        "com.trans.AlipayActivity",
        "com.trans.NdPayActivity",
    )
    component_tags = {"activity", "activity-alias", "service", "receiver", "provider"}
    for child in list(app):
        name = child.get(A + "name", "")
        if child.tag in component_tags and (
            name in remove_component_names
            or any(token in name.lower() for token in ("flurry", "mobclick", "umeng", "youmi", "alipay", "ndpay"))
        ):
            app.remove(child)
            continue
        if child.tag == "meta-data":
            meta_name = child.get(A + "name", "").lower()
            if any(token in meta_name for token in ("flurry", "umeng", "youmi", "alipay", "ndpay")) or meta_name in {"price", "payrecallurl"}:
                app.remove(child)
    tree.write(manifest, encoding="utf-8", xml_declaration=True)


def remove_resources_and_assets(root: Path) -> int:
    removed = 0
    needles = ("alipay", "ndpay", "youmi", "flurry", "umeng", "feedback")
    res = root / "res"
    if res.exists():
        for path in sorted(res.rglob("*"), reverse=True):
            if path.is_file() and any(n in path.name.lower() for n in needles):
                path.unlink()
                removed += 1
        for path in sorted(res.rglob("*"), reverse=True):
            if path.is_dir():
                try:
                    path.rmdir()
                except OSError:
                    pass

    assets = root / "assets"
    if assets.exists():
        for path in assets.rglob("*"):
            if path.is_file() and ("alipay_plugin" in path.name.lower() or any(n in path.name.lower() for n in needles)):
                path.unlink()
                removed += 1
    return removed


def write_bootstrap(root: Path, pak_size: int) -> None:
    target = root / "smali" / "com" / "trans" / "bej3bootstrap" / "EmbeddedPakApplication.smali"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(r'''.class public Lcom/trans/bej3bootstrap/EmbeddedPakApplication;
.super Landroid/app/Application;
.source "EmbeddedPakApplication.java"

.method public constructor <init>()V
    .locals 0
    invoke-direct {p0}, Landroid/app/Application;-><init>()V
    return-void
.end method

.method public onCreate()V
    .locals 2
    invoke-super {p0}, Landroid/app/Application;->onCreate()V
    invoke-virtual {p0}, Landroid/app/Application;->getAssets()Landroid/content/res/AssetManager;
    move-result-object v0
    invoke-virtual {p0}, Landroid/app/Application;->getFilesDir()Ljava/io/File;
    move-result-object v1
    invoke-static {v0, v1}, Lcom/trans/bej3bootstrap/EmbeddedPakApplication;->copyIfNeeded(Landroid/content/res/AssetManager;Ljava/io/File;)V
    :try_external
    const/4 v1, 0x0
    invoke-virtual {p0, v1}, Landroid/app/Application;->getExternalFilesDir(Ljava/lang/String;)Ljava/io/File;
    move-result-object v1
    if-eqz v1, :done
    invoke-static {v0, v1}, Lcom/trans/bej3bootstrap/EmbeddedPakApplication;->copyIfNeeded(Landroid/content/res/AssetManager;Ljava/io/File;)V
    :done
    return-void
.end method

.method private static copyIfNeeded(Landroid/content/res/AssetManager;Ljava/io/File;)V
    .locals 7
    :try_start
    invoke-virtual {p1}, Ljava/io/File;->mkdirs()Z
    new-instance v0, Ljava/io/File;
    const-string v1, "main.pak"
    invoke-direct {v0, p1, v1}, Ljava/io/File;-><init>(Ljava/io/File;Ljava/lang/String;)V
    invoke-virtual {v0}, Ljava/io/File;->length()J
    move-result-wide v1
    const-wide/32 v3, EXPECTED_PAK_BYTES
    cmp-long v5, v1, v3
    if-nez v5, :copy_file
    return-void

    :copy_file
    const-string v1, "embedded-data/main.pak"
    invoke-virtual {p0, v1}, Landroid/content/res/AssetManager;->open(Ljava/lang/String;)Ljava/io/InputStream;
    move-result-object v1
    new-instance v2, Ljava/io/FileOutputStream;
    invoke-direct {v2, v0}, Ljava/io/FileOutputStream;-><init>(Ljava/io/File;)V
    const/16 v3, 0x4000
    new-array v3, v3, [B
    :copy_loop
    invoke-virtual {v1, v3}, Ljava/io/InputStream;->read([B)I
    move-result v4
    if-lez v4, :copy_done
    const/4 v5, 0x0
    invoke-virtual {v2, v3, v5, v4}, Ljava/io/OutputStream;->write([BII)V
    goto :copy_loop

    :copy_done
    invoke-virtual {v2}, Ljava/io/OutputStream;->flush()V
    invoke-virtual {v2}, Ljava/io/OutputStream;->close()V
    invoke-virtual {v1}, Ljava/io/InputStream;->close()V
    :try_end
    goto :copy_return

    :catch_error
    move-exception v0
    :copy_return
    return-void
    .catch Ljava/lang/Exception; {:try_start .. :try_end} :catch_error
.end method
'''.replace("EXPECTED_PAK_BYTES", f"0x{pak_size:x}"), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--decoded", required=True, type=Path)
    args = ap.parse_args()
    root = args.decoded
    manifest = root / "AndroidManifest.xml"
    if not manifest.exists():
        raise SystemExit("Decoded APK folder does not contain AndroidManifest.xml")

    remove_manifest_entries(manifest)
    removed_smali = clean_smali(root)
    removed_res = remove_resources_and_assets(root)
    pak = root / "assets" / "embedded-data" / "main.pak"
    if not pak.is_file() or pak.stat().st_size < 100_000_000:
        raise RuntimeError("assets/embedded-data/main.pak is missing or unexpectedly small; refusing to build")

    write_bootstrap(root, pak.stat().st_size)

    print(f"Manifest stripped and bootstrap added.")
    print(f"Removed {removed_smali} smali classes/references and {removed_res} resource/asset files.")
    print(f"Embedded main.pak: {pak.stat().st_size:,} bytes")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(2)

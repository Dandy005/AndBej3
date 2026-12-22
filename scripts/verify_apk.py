#!/usr/bin/env python3
"""Fail the build if requested SDKs or the embedded payload were not handled."""
from __future__ import annotations
import sys
import zipfile
from pathlib import Path

apk = Path(sys.argv[1])
if not apk.is_file():
    raise SystemExit(f"APK not found: {apk}")

blocked_paths = (
    "assets/alipay_plugin231_0901.apk",
    "com/flurry/",
    "com/mobclick/",
    "com/feedback/",
    "net/youmi/",
    "com/alipay/",
    "com/nd/",
)
blocked_dex_strings = (
    b"Lcom/flurry/", b"Lcom/mobclick/", b"Lcom/feedback/", b"Lnet/youmi/",
    b"Lcom/alipay/", b"Lcom/nd/", b"Lcom/trans/AlipayActivity",
    b"Lcom/trans/NdPayActivity", b"Lcom/trans/NdView", b"Lcom/trans/PayItemsNd",
    b"Lcom/trans/PayItemsAlipay",
)
with zipfile.ZipFile(apk) as z:
    names = z.namelist()
    bad = [name for name in names if any(token in name for token in blocked_paths)]
    if bad:
        raise SystemExit("Forbidden SDK files remain in APK: " + ", ".join(bad[:30]))
    if "assets/embedded-data/main.pak" not in names:
        raise SystemExit("Embedded main.pak is missing from final APK")
    dex_names = [name for name in names if name.startswith("classes") and name.endswith(".dex")]
    dex = b"".join(z.read(name) for name in dex_names)
    leftovers = [token.decode("ascii") for token in blocked_dex_strings if token in dex]
    if leftovers:
        raise SystemExit("SDK class references remain in DEX: " + ", ".join(leftovers))
    if b"Lcom/trans/bej3bootstrap/EmbeddedPakApplication;" not in dex:
        raise SystemExit("Embedded-data bootstrap Application class is missing")
print("APK verification passed: selected SDKs absent; main.pak and bootstrap present.")

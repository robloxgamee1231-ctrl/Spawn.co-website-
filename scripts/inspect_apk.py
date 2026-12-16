#!/usr/bin/env python3
"""Inspect an Android APK without Java tooling.

Uses only the Python standard library (zlib/struct) to read:
  - AndroidManifest.xml (binary AXML -> package, version, label, SDKs, permissions)
  - classes*.dex -> string pool pre-scan for engine/framework fingerprints
  - assets/, lib/, res/ -> structural summary (what kind of app is this)

Usage:
  python3 scripts/inspect_apk.py path/to/file.apk
  python3 scripts/inspect_apk.py --json path/to/file.apk
  python3 scripts/inspect_apk.py --manifest-only path/to/file.apk
"""
from __future__ import annotations

import argparse
import json
import os
import re
import struct
import sys
import zipfile
from collections import Counter


# ---------------------------------------------------------------------------
# Binary Android XML (AXML) parser
# ---------------------------------------------------------------------------
RES_STRING_POOL_TYPE = 0x0001
RES_XML_TYPE = 0x0003
RES_XML_START_NAMESPACE_TYPE = 0x0100
RES_XML_END_NAMESPACE_TYPE = 0x0101
RES_XML_START_ELEMENT_TYPE = 0x0102
RES_XML_END_ELEMENT_TYPE = 0x0103
RES_XML_CDATA_TYPE = 0x0104
RES_XML_RESOURCE_MAP_TYPE = 0x0180

# Attribute resource IDs we care about (android namespace)
ANDROID_ATTR = {
    0x01010003: "name",
    0x01010001: "label",
    0x01010002: "icon",
    0x0101021B: "versionCode",
    0x0101021C: "versionName",
    0x0101020C: "minSdkVersion",
    0x01010270: "targetSdkVersion",
    0x01010271: "maxSdkVersion",
    0x01010010: "exported",
    0x0101000E: "enabled",
    0x01010009: "debuggable",
    0x0101000F: "process",
    0x01010006: "permission",
    0x01010007: "readPermission",
    0x01010008: "writePermission",
    0x01010024: "value",
    0x01010025: "resource",
    0x01010026: "mimeType",
    0x01010028: "scheme",
    0x01010029: "host",
    0x0101002A: "port",
    0x0101002B: "path",
    0x0101002C: "pathPrefix",
    0x0101002D: "pathPattern",
    0x0101002E: "authorities",
    0x0101000B: "screenOrientation",
    0x0101000C: "configChanges",
    0x0101000D: "launchMode",
    0x0101001E: "allowBackup",
    0x01010022: "minSdkVersion",
}


def _read_len8(data: bytes, pos: int) -> tuple[int, int]:
    first = data[pos]
    pos += 1
    if first & 0x80:
        return ((first & 0x7F) << 8) | data[pos], pos + 1
    return first, pos


def _read_len16(data: bytes, pos: int) -> tuple[int, int]:
    first = struct.unpack_from("<H", data, pos)[0]
    pos += 2
    if first & 0x8000:
        return ((first & 0x7FFF) << 16) | struct.unpack_from("<H", data, pos)[0], pos + 2
    return first, pos


def _read_string_pool(data: bytes, start: int, header_size: int) -> list[str]:
    # ResStringPool_header
    string_count, style_count, flags, strings_start, styles_start = struct.unpack_from(
        "<IIIII", data, start + 8
    )
    utf8 = bool(flags & (1 << 8))
    offsets = struct.unpack_from(f"<{string_count}I", data, start + header_size)
    base = start + strings_start
    out: list[str] = []
    for off in offsets:
        p = base + off
        try:
            if utf8:
                # two length fields: utf-16 length, then utf-8 byte length
                _, p = _read_len8(data, p)
                n, p = _read_len8(data, p)
                raw = data[p : p + n]
                out.append(raw.decode("utf-8", "replace"))
            else:
                n, p = _read_len16(data, p)
                raw = data[p : p + n * 2]
                out.append(raw.decode("utf-16le", "replace"))
        except Exception:
            out.append("")
    return out


def parse_axml(data: bytes) -> dict:
    if len(data) < 8:
        return {}
    file_type, header_size, file_size = struct.unpack_from("<HHI", data, 0)
    if file_type != RES_XML_TYPE:
        return {}
    strings: list[str] = []
    res_ids: list[int] = []
    pos = header_size
    root = None
    stack: list[dict] = []
    end = min(file_size, len(data))

    while pos + 8 <= end:
        ctype, chdr, csize = struct.unpack_from("<HHI", data, pos)
        if csize < 8:
            break
        if ctype == RES_STRING_POOL_TYPE:
            strings = _read_string_pool(data, pos, chdr)
        elif ctype == RES_XML_RESOURCE_MAP_TYPE:
            n = (csize - chdr) // 4
            res_ids = list(struct.unpack_from(f"<{n}I", data, pos + chdr))
        elif ctype == RES_XML_START_ELEMENT_TYPE:
            ext = pos + chdr
            ns_idx, name_idx, attr_start, attr_size, attr_count, id_idx, class_idx, style_idx = (
                struct.unpack_from("<IIHHHHHH", data, ext)
            )
            name = strings[name_idx] if name_idx < len(strings) else ""
            attrs = {}
            for i in range(attr_count):
                ap = ext + attr_start + i * attr_size
                if ap + 20 > len(data):
                    break
                a_ns, a_name, a_raw, v_size, v_res0, v_type, v_data = struct.unpack_from(
                    "<IIIHBBI", data, ap
                )
                key = strings[a_name] if a_name < len(strings) else f"attr_{a_name}"
                # Prefer android: resource-id names
                rid = res_ids[a_name] if a_name < len(res_ids) else 0
                if rid in ANDROID_ATTR:
                    key = ANDROID_ATTR[rid]
                val = _typed_value(v_type, v_data, a_raw, strings)
                attrs[key] = val
            node = {"name": name, "attrs": attrs, "children": []}
            if stack:
                stack[-1]["children"].append(node)
            else:
                root = node
            stack.append(node)
        elif ctype == RES_XML_END_ELEMENT_TYPE:
            if stack:
                stack.pop()
        pos += csize
    return {"root": root}


def _typed_value(v_type: int, v_data: int, v_raw: int, strings: list[str]):
    # Res_value types
    TYPE_NULL = 0x00
    TYPE_REFERENCE = 0x01
    TYPE_ATTRIBUTE = 0x02
    TYPE_STRING = 0x03
    TYPE_FLOAT = 0x04
    TYPE_DIMENSION = 0x05
    TYPE_FRACTION = 0x06
    TYPE_INT_DEC = 0x10
    TYPE_INT_HEX = 0x11
    TYPE_INT_BOOLEAN = 0x12
    if v_type == TYPE_STRING:
        return strings[v_data] if v_data < len(strings) else ""
    if v_type in (TYPE_INT_DEC, TYPE_INT_HEX):
        # signed int
        return v_data - (1 << 32) if v_data & 0x80000000 else v_data
    if v_type == TYPE_INT_BOOLEAN:
        return bool(v_data)
    if v_type == TYPE_REFERENCE:
        return f"@0x{v_data:08x}"
    if v_type == TYPE_FLOAT:
        return struct.unpack("<f", struct.pack("<I", v_data))[0]
    return v_data


def _find(node, name):
    if not node:
        return None
    for c in node.get("children", []):
        if c["name"] == name:
            return c
    return None


def _findall(node, name):
    if not node:
        return []
    return [c for c in node.get("children", []) if c["name"] == name]


def apk_manifest(axml: dict) -> dict:
    root = axml.get("root")
    if not root:
        return {}
    manifest = root if root.get("name") == "manifest" else _find(root, "manifest")
    if not manifest:
        return {}
    a = manifest["attrs"]
    out = {
        "package": a.get("package") or a.get("name"),
        "versionCode": a.get("versionCode"),
        "versionName": a.get("versionName"),
        "compileSdkVersion": a.get("compileSdkVersion"),
    }
    uses = _find(manifest, "uses-sdk")
    if uses:
        sa = uses["attrs"]
        out["minSdkVersion"] = sa.get("minSdkVersion")
        out["targetSdkVersion"] = sa.get("targetSdkVersion")
    app = _find(manifest, "application")
    app_label = None
    if app:
        aa = app["attrs"]
        app_label = aa.get("label")
        out["debuggable"] = aa.get("debuggable")
        out["allowBackup"] = aa.get("allowBackup")
        out["appName"] = app_label
        out["appName_from_resource"] = isinstance(app_label, str) and app_label.startswith("@")
        # main / launcher activity
        for act in _findall(app, "activity") + _findall(app, "activity-alias"):
            name = act["attrs"].get("name")
            if any(
                (f["attrs"].get("name") == "android.intent.action.MAIN")
                for f in _findall(act, "intent-filter")
            ) or any(
                _find(f, "category") and _find(f, "category")["attrs"].get("name") == "android.intent.category.LAUNCHER"
                for f in _findall(act, "intent-filter")
            ):
                out["launcherActivity"] = name
                break
        services = [s["attrs"].get("name") for s in _findall(app, "service")]
        if services:
            out["services"] = services
        providers = [s["attrs"].get("name") for s in _findall(app, "provider")]
        if providers:
            out["providers"] = providers
        # Native libraries declared
        libs = [s["attrs"].get("name") for s in _findall(app, "uses-library")]
        if libs:
            out["usesLibraries"] = libs
    perms = []
    for pe in _findall(manifest, "uses-permission") + _findall(manifest, "uses-permission-sdk-23"):
        n = pe["attrs"].get("name")
        if n:
            perms.append(n)
    out["permissions"] = perms
    features = [f["attrs"].get("name") for f in _findall(manifest, "uses-feature")]
    out["features"] = [f for f in features if f]
    return out


# ---------------------------------------------------------------------------
# Engine fingerprinting
# ---------------------------------------------------------------------------
ENGINE_SIGNATURES = [
    ("Unity", ["libunity.so", "libil2cpp.so", "unity3d", "assets/bin/Data", "globalgamemanagers"]),
    ("Godot", ["libgodot_android.so", "project.binary", "assets/godot", ".pck", "godot"]),
    ("Unreal", ["libUE4.so", "libUnreal.so", "assets/*.pak", "UE4-"]),
    ("Cordova / PhoneGap", ["assets/www/", "cordova.js", "cordova_plugins.js", "www/index.html"]),
    ("Capacitor", ["capacitor.config.json", "capacitor.plugins", "libcapacitor"]),
    ("Flutter", ["libflutter.so", "flutter_assets", "kernel_blob.bin"]),
    ("React Native", ["libreactnativejni.so", "index.android.bundle", "libhermes.so"]),
    ("Expo", ["expo", "expo-modules", "libexpo"]),
    ("LibGDX", ["libgdx.so", "libgdx-box2d.so"]),
    ("Cocos2d-x", ["libcocos2d", "assets/src/", "assets/res/"]),
    ("Defold", ["libdmengine.so", "game.projectc", "game.arcd"]),
    ("Construct 3", ["assets/c3runtime", "c3runtime.js", "offline.json"]),
    ("GDevelop", ["gdjs", "assets/gdjs"]),
    ("GameMaker", ["libyoyo.so", "game.unx", "options.ini"]),
    ("Rive / WebGL (custom)", ["libwebview", "assets/index.html"]),
]

WEB_TRACES = [
    "cordova.js", "cordova_plugins.js", "capacitor.config.json", "index.html",
    "assets/www/index.html", "www/index.html", "assets/public/index.html",
    "assets/index.html", "c3runtime.js", "gdjs",
]


def _all_names(zf: zipfile.ZipFile) -> list[str]:
    try:
        return zf.namelist()
    except Exception:
        return []


def _scan_dex_strings(zf: zipfile.ZipFile, names: list[str], max_bytes: int = 6_000_000) -> list[str]:
    """Pull printable strings from classes*.dex without parsing the format in detail."""
    found: set[str] = set()
    budget = max_bytes
    for n in names:
        if not re.match(r"classes\d*\.dex$", n):
            continue
        if budget <= 0:
            break
        try:
            raw = zf.read(n)[:budget]
        except Exception:
            continue
        budget -= len(raw)
        # UTF-8 dex strings: length-prefixed uleb128, look for ASCII runs
        for m in re.finditer(rb"[\x20-\x7e]{4,}", raw):
            s = m.group().decode("ascii", "ignore")
            if len(s) > 80:
                continue
            found.add(s)
            if len(found) > 60_000:
                return list(found)
    return list(found)


def detect_engine(names: list[str], dex_strings: list[str]) -> dict:
    joined = "\n".join(names)
    hits = []
    for engine, sigs in ENGINE_SIGNATURES:
        score = 0
        for sig in sigs:
            if sig.startswith("lib") and (sig + "" in joined):
                score += 3
            elif sig.endswith("/") and sig in joined:
                score += 2
            elif sig in joined:
                score += 1
            elif any(sig.lower() in s.lower() for s in dex_strings[:4000]):
                score += 1
        if score:
            hits.append({"engine": engine, "score": score})
    hits.sort(key=lambda h: -h["score"])
    return {"top": hits[0]["engine"] if hits else "Unknown / native", "scores": hits[:5]}


def classify(names: list[str], eng: dict, dex_strings: list[str]) -> dict:
    web_traces = [t for t in WEB_TRACES if any(t in n for n in names)]
    libs = sorted({n for n in names if n.startswith("lib/") and n.endswith(".so")})
    abis = sorted({n.split("/")[1] for n in libs if n.count("/") >= 2})
    assets = [n for n in names if n.startswith("assets/")]
    res = [n for n in names if n.startswith("res/")]
    dex = [n for n in names if re.match(r"classes\d*\.dex$", n)]
    return {
        "webTraces": web_traces,
        "nativeLibs": libs[:80],
        "nativeLibCount": len(libs),
        "abis": abis,
        "assetCount": len(assets),
        "resCount": len(res),
        "dexCount": len(dex),
        "engine": eng["top"],
        "engineScores": eng["scores"],
    }


# ---------------------------------------------------------------------------
# Main inspection
# ---------------------------------------------------------------------------
def read_label_from_arsc(zf: zipfile.ZipFile, res_id: str | None) -> str | None:
    """Best-effort: resolve @0x7fxxxxxx label via resources.arsc (string pool scan)."""
    if not res_id or not res_id.startswith("@0x"):
        return None
    try:
        raw = zf.read("resources.arsc")
    except Exception:
        return None
    try:
        rid = int(res_id[1:], 16)
        # resource table: global string pool is near the start
        # find RES_TABLE_TYPE header
        if len(raw) < 12:
            return None
        t_type, t_hdr, t_size = struct.unpack_from("<HHI", raw, 0)
        if t_type != 0x0002:
            return None
        pos = t_hdr
        # package count
        pkg_count = struct.unpack_from("<I", raw, 8)[0]
        # first chunk after table header should be the global string pool
        pool_strings: list[str] = []
        chunk_pos = t_hdr
        # iterate chunks; package chunks reference string pool indices for names
        # we can locate the resource entry for rid by scanning package chunks
        while chunk_pos + 8 <= len(raw):
            ctype, chdr, csize = struct.unpack_from("<HHI", raw, chunk_pos)
            if csize < 8:
                break
            if ctype == RES_STRING_POOL_TYPE and not pool_strings:
                pool_strings = _read_string_pool(raw, chunk_pos, chdr)
            elif ctype == 0x0200:  # RES_TABLE_PACKAGE_TYPE
                pkg_id = struct.unpack_from("<I", raw, chunk_pos + 8)[0]
                if (rid >> 24) & 0xFF == pkg_id:
                    # parse type string pool + key string pool + type specs
                    p = chunk_pos + chdr
                    # header::StringPool typeStrings, lastPublicType, keyStrings, lastPublicKey
                    type_strings_off, _, key_strings_off, _ = struct.unpack_from("<IIII", raw, chunk_pos + 8 + 256 - 256)  # placeholder
                    # The package header fields: id(4), name(256 bytes UTF16), typeStrings(4), lastPublicType(4), keyStrings(4), lastPublicKey(4)
                    type_off, _, key_off, _ = struct.unpack_from("<IIII", raw, chunk_pos + 8 + 256)
                    type_pool = _read_string_pool(raw, chunk_pos + type_off, struct.unpack_from("<H", raw, chunk_pos + type_off + 2)[0]) if type_off else []
                    key_pool = _read_string_pool(raw, chunk_pos + key_off, struct.unpack_from("<H", raw, chunk_pos + key_off + 2)[0]) if key_off else []
                    type_id = (rid >> 16) & 0xFF
                    entry_idx = rid & 0xFFFF
                    # walk sub-chunks
                    q = p
                    while q + 8 <= chunk_pos + csize:
                        st, shdr, ssize = struct.unpack_from("<HHI", raw, q)
                        if ssize < 8:
                            break
                        if st == 0x0201:  # RES_TABLE_TYPE_TYPE
                            tid = raw[q + 8]
                            entry_count, entries_start = struct.unpack_from("<II", raw, q + 12)
                            # flags at q+9 (0x01 sparse), q+10 (0x02 offset16)
                            flags = raw[q + 9]
                            if tid == type_id and entry_idx < entry_count:
                                if flags & 0x01:  # sparse
                                    sp = q + shdr
                                    for i in range(entry_count):
                                        idx, off = struct.unpack_from("<HH", raw, sp + i * 4)
                                        if idx == entry_idx:
                                            ep = q + entries_start + off * 4
                                            _parse_entry(raw, ep, q, pool_strings, key_pool, type_pool, tid)
                                            return _parse_entry(raw, ep, q, pool_strings, key_pool, type_pool, tid)
                                else:
                                    off = struct.unpack_from("<I", raw, q + shdr + entry_idx * 4)[0]
                                    if off != 0xFFFFFFFF:
                                        ep = q + entries_start + off
                                        r = _parse_entry(raw, ep, q, pool_strings, key_pool, type_pool, tid)
                                        if r:
                                            return r
                        q += ssize
            chunk_pos += csize
    except Exception:
        return None
    return None


def _parse_entry(raw, ep, type_chunk, global_pool, key_pool, type_pool, type_id):
    try:
        size, flags, key_idx = struct.unpack_from("<HHI", raw, ep)
        if flags & 0x01:  # complex/bag; skip
            return None
        # ResTable_entry simple: size(2), flags(2), key(4), then Res_value (size2, res0, type1, data4)
        v_size, v_res0, v_type, v_data = struct.unpack_from("<HBBI", raw, ep + size)
        if v_type == 0x03:  # string
            return global_pool[v_data] if v_data < len(global_pool) else None
        return None
    except Exception:
        return None


def human_size(n: int) -> str:
    mb = n / 1024 / 1024
    return f"{mb:.1f} MB" if mb < 1024 else f"{mb / 1024:.2f} GB"


def field_report(path: str) -> dict:
    st = os.stat(path)
    out: dict = {
        "file": os.path.basename(path),
        "size": st.st_size,
        "sizeHuman": human_size(st.st_size),
        "valid": False,
        "warnings": [],
    }
    if st.st_size < 1024 * 1024:
        out["warnings"].append(
            f"file is only {st.st_size:,} bytes — real APKs are usually 5 MB+; this may be a test/stub file"
        )
    if not zipfile.is_zipfile(path):
        out["error"] = "not a zip/APK file"
        return out
    try:
        zf = zipfile.ZipFile(path)
    except Exception as e:
        out["error"] = f"cannot open zip: {e}"
        return out
    with zf:
        names = _all_names(zf)
        out["valid"] = "AndroidManifest.xml" in names
        out["fileCount"] = len(names)
        out["hasManifest"] = "AndroidManifest.xml" in names
        out["hasDex"] = any(re.match(r"classes\d*\.dex$", n) for n in names)
        out["hasResourcesArsc"] = "resources.arsc" in names

        manifest: dict = {}
        try:
            axml = parse_axml(zf.read("AndroidManifest.xml"))
            manifest = apk_manifest(axml)
        except Exception as e:
            manifest = {"error": f"manifest parse failed: {e}"}

        if manifest.get("appName") and str(manifest["appName"]).startswith("@0x"):
            resolved = read_label_from_arsc(zf, manifest["appName"])
            if resolved:
                manifest["appNameResolved"] = resolved

        dex_strings = _scan_dex_strings(zf, names) if out["hasDex"] else []
        eng = detect_engine(names, dex_strings)
        cls = classify(names, eng, dex_strings)

        out["manifest"] = manifest
        out["package"] = manifest.get("package")
        out["versionName"] = manifest.get("versionName")
        out["versionCode"] = manifest.get("versionCode")
        out["minSdkVersion"] = manifest.get("minSdkVersion")
        out["targetSdkVersion"] = manifest.get("targetSdkVersion")
        out["label"] = manifest.get("appNameResolved") or manifest.get("appName")
        out["engine"] = eng["top"]
        out["engineScores"] = eng["scores"]
        out["classification"] = cls

        # quick portability verdict
        top_engine = eng["top"]
        web = bool(cls["webTraces"]) or top_engine in ("Cordova / PhoneGap", "Capacitor", "Construct 3", "GDevelop")
        if web:
            verdict = "web-wrapper"
            note = (
                "This looks like a web-technology app wrapped in an APK. Its HTML/JS/CSS should run directly "
                "in a browser after extraction from assets/."
            )
        elif top_engine in ("Unity", "Godot", "Unreal", "LibGDX", "Cocos2d-x", "GameMaker", "Defold"):
            verdict = "native-game-engine"
            note = (
                f"Built with {top_engine}. An APK cannot be re-exported without the engine project; "
                "porting needs the original project exported for WebGL/HTML5 or an HTML5 rebuild. "
                "Assets (textures, audio, data) can still be extracted for the rebuild."
            )
        elif top_engine == "Flutter":
            verdict = "flutter"
            note = "Flutter app — Flutter supports web builds, but the APK is ARM/native code and can't be turned back into a web build from the APK alone."
        elif top_engine == "React Native":
            verdict = "react-native"
            note = "React Native app — the JS bundle is in assets/index.android.bundle; UI is native, so a browser port means rebuilding the screens on the web stack (e.g. React Native Web)."
        else:
            verdict = "native-android"
            note = "Native Android app (Java/Kotlin). The APK is compiled Dalvik bytecode, so a browser port means a rebuild of the screens/features; assets and resources can be extracted and reused."
        out["portability"] = {"verdict": verdict, "engine": top_engine, "note": note}
        return out


def print_report(rep: dict) -> None:
    print(f"== {rep['file']} — {rep.get('sizeHuman', '?')} ==")
    if not rep.get("valid") and rep.get("error"):
        print("ERROR:", rep["error"])
        return
    m = rep.get("manifest", {})
    print(f"Package       : {m.get('package')}")
    print(f"App label     : {rep.get('label')}  (raw: {m.get('appName')})")
    print(f"Version       : {m.get('versionName')} ({m.get('versionCode')})")
    print(f"Min / Target  : SDK {m.get('minSdkVersion')} / {m.get('targetSdkVersion')}")
    print(f"Launcher      : {m.get('launcherActivity')}")
    perms = m.get("permissions") or []
    print(f"Permissions   : ({len(perms)})")
    for p in perms[:40]:
        print(f"   - {p}")
    if len(perms) > 40:
        print(f"   ... +{len(perms) - 40} more")
    cls = rep.get("classification", {})
    print(f"Engine guess  : {rep.get('engine')}")
    for h in rep.get("engineScores", []):
        print(f"   - {h['engine']}: score {h['score']}")
    print(f"Native libs   : {cls.get('nativeLibCount')}  ABIs: {', '.join(cls.get('abis', [])) or '—'}")
    print(f"Files         : {rep.get('fileCount')}  (assets: {cls.get('assetCount')}, res: {cls.get('resCount')}, dex: {cls.get('dexCount')})")
    if cls.get("webTraces"):
        print(f"Web traces    : {', '.join(cls['webTraces'][:10])}")
    p = rep.get("portability", {})
    print(f"\nVerdict       : {p.get('verdict')} ({p.get('engine')})")
    print(f"  {p.get('note')}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Inspect an Android APK")
    ap.add_argument("apk", help="path to .apk")
    ap.add_argument("--json", action="store_true", help="JSON output")
    ap.add_argument("--manifest-only", action="store_true", help="only print manifest info")
    args = ap.parse_args()
    if not os.path.isfile(args.apk):
        print(f"not found: {args.apk}", file=sys.stderr)
        return 2
    try:
        rep = field_report(args.apk)
    except Exception as e:
        print(f"inspection failed: {e}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(rep, indent=2, default=str))
    else:
        print_report(rep)
    return 0


if __name__ == "__main__":
    sys.exit(main())

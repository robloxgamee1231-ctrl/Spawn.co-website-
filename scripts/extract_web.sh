#!/usr/bin/env bash
# Extract the web payload of a WebView/Cordova/Capacitor APK into public/game/
# Usage: scripts/extract_web.sh apk/Spawn.apk [target-dir]
set -euo pipefail

APK="${1:?usage: scripts/extract_web.sh <apk> [target-dir]}"
TARGET="${2:-public/game}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TARGET="${TARGET#./}"
[[ "$TARGET" = /* ]] || TARGET="$ROOT/$TARGET"

[[ -f "$APK" ]] || { echo "APK not found: $APK" >&2; exit 1; }
command -v python3 >/dev/null || { echo "python3 required" >&2; exit 1; }

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

python3 - "$APK" "$TMP" <<'PY'
import sys, zipfile, os
apk, out = sys.argv[1], sys.argv[2]
candidates = [
    "assets/www/", "assets/public/", "assets/web/", "assets/dist/",
    "assets/game/", "assets/app/", "assets/", "www/",
]
zf = zipfile.ZipFile(apk)
names = zf.namelist()
picked = None
for c in candidates:
    hits = [n for n in names if n.startswith(c) and (n.endswith(".html") or n.endswith(".js"))]
    if hits:
        picked = c
        break
if not picked:
    sys.exit("No web assets found in the APK (looked for " + ", ".join(candidates) + ")")
print(f"web root: {picked} ({sum(1 for n in names if n.startswith(picked))} files)")
extracted = 0
total = 0
for n in names:
    if not n.startswith(picked) or n.endswith("/"):
        continue
    rel = n[len(picked):]
    if not rel or rel.endswith((".apk", ".dex", ".so")):
        continue
    dest = os.path.join(out, rel)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with zf.open(n) as src, open(dest, "wb") as dst:
        while True:
            chunk = src.read(1024 * 1024)
            if not chunk:
                break
            dst.write(chunk)
            total += len(chunk)
    extracted += 1
print(f"extracted {extracted} files, {total/1024/1024:.1f} MB")
PY

mkdir -p "$TARGET"
rm -rf "$TARGET/_web" && mkdir -p "$TARGET/_web"
cp -R "$TMP/." "$TARGET/_web/"

# Pick the entry HTML
ENTRY=""
for e in index.html www/index.html public/index.html game.html index-game.html; do
  if [[ -f "$TARGET/_web/$e" ]]; then ENTRY="$e"; break; fi
done
if [[ -z "$ENTRY" ]]; then
  ENTRY="$(cd "$TARGET/_web" && find . -maxdepth 2 -name '*.html' | head -1 | sed 's|^\./||')"
fi
[[ -n "$ENTRY" ]] || { echo "No entry HTML found under $TARGET/_web" >&2; exit 1; }

# If the root-level entry exists, lift the web root to public/game/_web and point play.html at it
cat > "$TARGET/play.html" <<EOF
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
<title>Spawn — Play</title>
<style>html,body{margin:0;height:100%;background:#05070c}iframe{width:100%;height:100%;border:0;display:block}</style>
</head>
<body>
<iframe src="./_web/$ENTRY" title="Spawn" allow="autoplay; fullscreen; gamepad; clipboard-write; accelerometer; gyroscope"></iframe>
</body>
</html>
EOF
echo "wrote $TARGET/play.html (entry: _web/$ENTRY)"
echo "The /game/ route now redirects to it; /api/status will report game: true."

# Spawn website

The browser home for **Spawn**: a landing page, a playable browser port slot, and a direct download for the Android APK. Brand-new repo, ready for the APK upload.

## Run it locally

```bash
npm run dev
# → http://localhost:3000
```

(Plain Node, no dependencies. The server binds `0.0.0.0` and accepts any Host, so the Arena preview proxy and phone on the same Wi-Fi both work.)

## Pages

- `/` — landing page (hero, play stage, features, APK download card, how-the-port-works, FAQ)
- `/game/` — the browser port. Currently a holding page; it auto-redirects to a playable build when one exists at `/game/play.html` (or `/game/build/index.html`)
- `/apk/<file>` — serves anything in `apk/`; `/apk/` lists uploads
- `/api/status` — JSON: `{ apk: [{ name, size, info }], game: bool }` — drives the live status pills and the download card

## Sending me the APK (under 100 MB)

1. GitHub → this repo → **Add file → Upload files**
2. Drag in your `.apk`, name it `Spawn.apk`
3. Commit to `main` (or a branch) — then say "it's on main" in the chat

The website picks it up automatically: the download card switches on with file size, version and package name, and `/apk/Spawn.apk` becomes live.

Limits: GitHub blocks files over 100 MB from git. If the APK is bigger, tell me and we'll find another route.

## Inspect an APK

No Java here, so the repo ships a pure-Python inspector:

```bash
python3 scripts/inspect_apk.py apk/Spawn.apk        # human report
python3 scripts/inspect_apk.py --json apk/Spawn.apk # machine JSON
```

It reads the binary `AndroidManifest.xml` (package, version, label, SDKs, permissions, launcher activity), scans `.dex` strings and file names to fingerprint the engine (Unity, Godot, Flutter, Cordova, Capacitor, React Native, …), and prints a portability verdict:

- **web-wrapper** — HTML/JS app inside WebView → extract and serve directly
- **native-game-engine** — Unity/Godot/Unreal → needs original project for a web export, or an HTML5 rebuild
- **native-android / flutter / react-native** — rebuild screens on web stack, reuse extracted assets

## After the APK lands

The port route depends on what the inspector says:

- Web wrapper → `scripts/extract_web.sh apk/Spawn.apk` pulls `assets/www` into `public/game/` and the play stage goes live
- Engine game → extract assets into `public/game/assets/`, rebuild gameplay for WebGL/HTML5
- Native app → rebuild UI on the web stack, keeping the APK download alongside

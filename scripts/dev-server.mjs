// Minimal static dev server for the Spawn website.
// - Serves ./public  (and ./apk at /apk so the uploaded APK can be downloaded)
// - /api/status reports which APK uploads exist + whether a browser build is live
// - Binds 0.0.0.0 so the Arena preview proxy can reach it
// - Accepts any Host / Origin (the preview uses https://<port>-<id>.e2b.app)
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { execFile } from 'node:child_process';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const PUBLIC_DIR = path.join(ROOT, 'public');
const APK_DIR = path.join(ROOT, 'apk');
const PORT = Number(process.env.PORT || 3000);

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.gif': 'image/gif',
  '.ico': 'image/x-icon',
  '.ico': 'image/x-icon',
  '.woff2': 'font/woff2',
  '.mp3': 'audio/mpeg',
  '.ogg': 'audio/ogg',
  '.wav': 'audio/wav',
  '.wasm': 'application/wasm',
  '.txt': 'text/plain; charset=utf-8',
  '.apk': 'application/vnd.android.package-archive',
};

function safeJoin(base, urlPath) {
  const decoded = decodeURIComponent(urlPath.split('?')[0]);
  const target = path.normalize(path.join(base, decoded));
  if (!target.startsWith(base)) return null;
  return target;
}

function send(res, status, body, headers = {}) {
  res.writeHead(status, { 'Content-Type': 'text/plain; charset=utf-8', ...headers });
  res.end(body);
}

function serveFile(req, res, filePath) {
  fs.stat(filePath, (err, stat) => {
    if (err || !stat.isFile()) return notFound(res);
    const ext = path.extname(filePath).toLowerCase();
    const type = MIME[ext] || 'application/octet-stream';
    const headers = {
      'Content-Type': type,
      'Cache-Control': ext === '.html' ? 'no-cache' : 'public, max-age=300',
    };

    // Range support (large APK / media downloads with resume)
    const range = req.headers.range;
    if (range && /^bytes=\d*-\d*$/.test(range)) {
      const [startStr, endStr] = range.replace('bytes=', '').split('-');
      let start = startStr === '' ? Math.max(0, stat.size - Number(endStr)) : Number(startStr);
      let end = startStr === '' || endStr === '' ? stat.size - 1 : Number(endStr);
      if (isNaN(start) || isNaN(end) || start > end || start >= stat.size) {
        res.writeHead(416, { 'Content-Range': `bytes */${stat.size}` });
        return res.end();
      }
      end = Math.min(end, stat.size - 1);
      res.writeHead(206, {
        ...headers,
        'Content-Range': `bytes ${start}-${end}/${stat.size}`,
        'Accept-Ranges': 'bytes',
        'Content-Length': end - start + 1,
      });
      if (req.method === 'HEAD') return res.end();
      return fs.createReadStream(filePath, { start, end }).pipe(res);
    }

    headers['Accept-Ranges'] = 'bytes';
    headers['Content-Length'] = stat.size;
    res.writeHead(200, headers);
    if (req.method === 'HEAD') return res.end();
    fs.createReadStream(filePath).pipe(res);
  });
}

function notFound(res) {
  return send(res, 404, 'Not found');
}

/* ---- APK / build status ---- */
const STATUS_CACHE = { at: 0, data: null };
const statusCacheTtlMs = 2_000;

function listApkFiles() {
  if (!fs.existsSync(APK_DIR)) return [];
  return fs
    .readdirSync(APK_DIR)
    .filter((f) => /\.(apk|aab|xapk|apks)$/i.test(f))
    .map((f) => {
      const full = path.join(APK_DIR, f);
      const stat = fs.statSync(full);
      return { name: f, size: stat.size, mtimeMs: stat.mtimeMs, path: full };
    })
    .sort((a, b) => b.mtimeMs - a.mtimeMs);
}

function inspectApk(filePath) {
  return new Promise((resolve) => {
    const inspector = path.join(ROOT, 'scripts', 'inspect_apk.py');
    if (!fs.existsSync(inspector)) return resolve({});
    execFile(
      'python3',
      [inspector, '--json', filePath],
      { timeout: 15_000, maxBuffer: 2 * 1024 * 1024 },
      (err, stdout) => {
        if (err) return resolve({});
        try {
          resolve(JSON.parse(stdout));
        } catch {
          resolve({});
        }
      }
    );
  });
}

async function buildStatus() {
  const now = Date.now();
  if (STATUS_CACHE.data && now - STATUS_CACHE.at < statusCacheTtlMs) return STATUS_CACHE.data;

  const apks = listApkFiles();
  const apk = [];
  for (const f of apks) {
    const info = await inspectApk(f.path);
    apk.push({ name: f.name, size: f.size, info });
  }

  const gameDir = path.join(PUBLIC_DIR, 'game');
  const gameReady =
    fs.existsSync(gameDir) &&
    ['play.html', 'game.html', 'index-game.html', path.join('build', 'index.html')].some((rel) =>
      fs.existsSync(path.join(gameDir, rel))
    );

  const data = {
    generatedAt: new Date().toISOString(),
    apk,
    game: gameReady,
  };
  STATUS_CACHE.at = now;
  STATUS_CACHE.data = data;
  return data;
}

const server = http.createServer((req, res) => {
  const url = req.url || '/';
  let filePath;

  if (url === '/api/status' || url.startsWith('/api/status?')) {
    buildStatus()
      .then((data) => {
        res.writeHead(200, {
          'Content-Type': 'application/json; charset=utf-8',
          'Cache-Control': 'no-store',
          'Access-Control-Allow-Origin': '*',
        });
        res.end(JSON.stringify(data));
      })
      .catch((err) => send(res, 500, `status error: ${err.message}`));
    return;
  }

  if (url === '/apk' || url === '/apk/') {
    // List the APK folder as a tiny index so the upload is discoverable
    if (fs.existsSync(APK_DIR)) {
      const files = fs.readdirSync(APK_DIR).filter((f) => /\.(apk|aab|xapk|apks|zip)$/i.test(f));
      if (files.length) {
        const list = files
          .map((f) => {
            const s = fs.statSync(path.join(APK_DIR, f));
            const mb = (s.size / 1024 / 1024).toFixed(1);
            return `<li><a href="/apk/${encodeURIComponent(f)}">${f}</a> (${mb} MB)</li>`;
          })
          .join('');
        res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
        return res.end(`<!doctype html><meta charset="utf-8"><title>APK uploads</title><ul>${list}</ul>`);
      }
    }
    return notFound(res);
  }

  if (url.startsWith('/apk/')) {
    const p = safeJoin(APK_DIR, url.slice('/apk'.length));
    if (!p) return notFound(res);
    return serveFile(req, res, p);
  }

  const clean = url.split('?')[0];
  if (clean === '/') filePath = path.join(PUBLIC_DIR, 'index.html');
  else {
    filePath = safeJoin(PUBLIC_DIR, clean);
    if (!filePath) return notFound(res);
    // SPA-ish fallback: extensionless paths try .html, then index.html
    if (!fs.existsSync(filePath)) {
      if (!path.extname(clean) && fs.existsSync(filePath + '.html')) filePath += '.html';
      else return notFound(res);
    }
  }
  if (fs.existsSync(filePath) && fs.statSync(filePath).isDirectory()) {
    filePath = path.join(filePath, 'index.html');
  }
  return serveFile(req, res, filePath);
});

server.listen(PORT, '0.0.0.0', () => {
  console.log(`Spawn website dev server → http://0.0.0.0:${PORT}`);
});

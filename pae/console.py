#!/usr/bin/env python3
"""PAE 控制台：统一列出 python-agents-examples 全部示例，按需拉起/停止对应 agent 进程。"""
import base64
import hashlib
import hmac
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

REPO = Path(os.environ.get("PAE_REPO", "/app/repo"))
PORT = int(os.environ.get("PAE_PORT", "8080"))
AGENT_LIVEKIT_URL = os.environ.get("PAE_AGENT_LIVEKIT_URL") or os.environ.get("LIVEKIT_URL", "ws://livekit.livekit.svc.cluster.local:7880")
LIVEKIT_HTTP_URL = os.environ.get("PAE_LIVEKIT_HTTP_URL", "http://livekit.livekit.svc.cluster.local:7880")
API_KEY = os.environ.get("LIVEKIT_API_KEY", "")
API_SECRET = os.environ.get("LIVEKIT_API_SECRET", "")
MAX_RUNNING = int(os.environ.get("PAE_MAX_RUNNING", "4"))
SINGLE_ACTIVE = os.environ.get("PAE_SINGLE_ACTIVE", "1") != "0"
LOG_KEEP = 300
PREFIX = "/pae"

KEY_RE = re.compile(r"\b([A-Z][A-Z0-9_]{2,40}_(?:API_KEY|KEY|SECRET|TOKEN|APP_ID|APP_SECRET|PROJECT_ID|MODEL|VOICE_ID|URL))\b")
RUN_RE = re.compile(r"cli\.run_app\s*\(")


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "example"


def read_text(path, limit=None):
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            return fh.read() if limit is None else fh.read(limit)
    except OSError:
        return ""


def load_index():
    idx = {}
    for cand in (REPO / "docs" / "index.yaml",):
        if not cand.exists():
            continue
        try:
            import yaml  # type: ignore

            data = yaml.safe_load(read_text(cand)) or {}
            for item in data.get("examples") or []:
                fp = item.get("file_path") or ""
                if fp:
                    idx[fp] = item
        except Exception as exc:  # pragma: no cover
            print("index parse failed:", exc, flush=True)
    return idx


def pick_python_files(directory):
    out = []
    for p in sorted(directory.glob("*.py")):
        name = p.name
        if name.startswith("test_") or name.endswith("_test.py") or name == "__init__.py":
            continue
        out.append(p)
    return out


def build_catalog():
    index = load_index()
    items = []
    seen = set()

    def add_item(pyfile, root_kind, root_name):
        rel = str(pyfile.relative_to(REPO))
        if rel in seen:
            return
        seen.add(rel)
        info = index.get(rel, {})
        text = read_text(pyfile, 40000)
        title = info.get("title") or pyfile.parent.name.replace("-", " ").replace("_", " ").title()
        desc = info.get("description") or ""
        if not desc:
            m = re.search(r'^\s*"""(.*?)"""', text, re.S)
            if m:
                desc = " ".join(m.group(1).strip().split())[:240]
        item_id = slug(rel) if root_kind != "complex-agents" else slug(rel)
        keys = sorted(set(KEY_RE.findall(text)))
        items.append(
            {
                "id": item_id,
                "title": title,
                "category": info.get("category") or root_name,
                "group": root_kind,
                "path": rel,
                "dir": str(pyfile.parent.relative_to(REPO)),
                "file": pyfile.name,
                "description": desc,
                "tags": info.get("tags") or [],
                "difficulty": info.get("difficulty") or "",
                "demonstrates": info.get("demonstrates") or [],
                "envKeys": keys[:12],
            }
        )

    docs_dir = REPO / "docs" / "examples"
    if docs_dir.is_dir():
        for sub in sorted(docs_dir.iterdir()):
            if not sub.is_dir():
                continue
            for py in pick_python_files(sub):
                add_item(py, "docs", "basics")

    cplx = REPO / "complex-agents"
    if cplx.is_dir():
        for py in sorted(cplx.rglob("*.py")):
            rel_parts = py.relative_to(cplx).parts
            if any(p in ("tests", "__pycache__", ".venv", "node_modules") for p in rel_parts):
                continue
            if py.name.startswith("test_") or py.name.endswith("_test.py") or py.name == "__init__.py":
                continue
            text = read_text(py, 60000)
            if RUN_RE.search(text):
                add_item(py, "complex-agents", rel_parts[0].replace("-", " "))

    items.sort(key=lambda x: (x["group"], x["category"], x["title"]))
    return items


CATALOG = build_catalog()
BY_ID = {it["id"]: it for it in CATALOG}
STATE_LOCK = threading.RLock()  # 可重入：避免持锁时被再次获取导致死锁
RUNS = {}


def jwt_token(grants):
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "iss": API_KEY,
        "sub": API_KEY,
        "nbf": int(time.time()) - 10,
        "exp": int(time.time()) + 600,
    }
    payload.update(grants)
    enc = lambda obj: base64.urlsafe_b64encode(json.dumps(obj, separators=(",", ":")).encode()).rstrip(b"=").decode()
    signing_input = enc(header) + "." + enc(payload)
    sig = hmac.new(API_SECRET.encode(), signing_input.encode(), hashlib.sha256).digest()
    return signing_input + "." + base64.urlsafe_b64encode(sig).rstrip(b"=").decode()


def ensure_room(room):
    if not API_KEY or not API_SECRET:
        return "skipped: no api key"
    try:
        token = jwt_token({"video": {"roomCreate": True, "roomList": True}})
        body = json.dumps({"name": room}).encode()
        req = urllib.request.Request(
            LIVEKIT_HTTP_URL.rstrip("/") + "/twirp/livekit.RoomService/CreateRoom",
            data=body,
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + token},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            return "created: HTTP %s" % resp.status
    except Exception as exc:
        return "create skipped: %s" % exc


class Run:
    def __init__(self, item_id):
        self.id = item_id
        self.room = "pae-" + re.sub(r"[^a-z0-9-]", "", item_id)[:24] + "-" + os.urandom(2).hex()
        self.proc = None
        self.logs = deque(maxlen=LOG_KEEP)
        self.started = time.time()
        self.ended = None
        self.status = "starting"
        self.exit_code = None
        self.room_note = ""
        self.worker_ready = False

    def log_line(self, line):
        ts = time.strftime("%H:%M:%S")
        self.logs.append(ts + " " + line.rstrip()[:500])


def pump_logs(run):
    try:
        for raw in iter(run.proc.stdout.readline, ""):
            run.log_line(raw)
            if not run.worker_ready and "registered worker" in raw:
                run.worker_ready = True
                run.log_line("[pae] worker 已注册，现在可以点击「进入房间」")
    except Exception as exc:
        run.log_line("log pump error: %s" % exc)
    run.exit_code = run.proc.wait()
    run.ended = time.time()
    run.status = "stopped" if run.exit_code == 0 else "exited(%s)" % run.exit_code


def start_example(item_id):
    item = BY_ID.get(item_id)
    if not item:
        return 404, {"error": "unknown example: %s" % item_id}
    with STATE_LOCK:
        running = [r for r in RUNS.values() if r.proc is not None and r.proc.poll() is None]
        if item_id in RUNS and RUNS[item_id].proc is not None and RUNS[item_id].proc.poll() is None:
            return 409, {"error": "already running", "room": RUNS[item_id].room}
        # 注意：不能在持有 STATE_LOCK 时调用 stop_example（它会再次获取同一把
        # 不可重入的 threading.Lock，导致永久死锁、/api/status 全部挂起）。
        to_stop = [r.id for r in running] if SINGLE_ACTIVE else []
    for other_id in to_stop:
        stop_example(other_id)
    with STATE_LOCK:
        running = [r for r in RUNS.values() if r.proc is not None and r.proc.poll() is None]
        if item_id in RUNS and RUNS[item_id].proc is not None and RUNS[item_id].proc.poll() is None:
            return 409, {"error": "already running", "room": RUNS[item_id].room}
        if len(running) >= MAX_RUNNING:
            return 429, {"error": "已达并发上限 %d，请先停止一个示例" % MAX_RUNNING, "running": [r.id for r in running]}
        run = Run(item_id)
        RUNS[item_id] = run
    workdir = REPO / item["dir"]
    script = workdir / item["file"]
    env = os.environ.copy()
    env.update(
        {
            "LIVEKIT_URL": AGENT_LIVEKIT_URL,
            "LIVEKIT_API_KEY": API_KEY,
            "LIVEKIT_API_SECRET": API_SECRET,
            "PYTHONUNBUFFERED": "1",
        }
    )
    cmd = [sys.executable, "-u", str(script), "dev"]
    try:
        run.proc = subprocess.Popen(
            cmd,
            cwd=str(workdir),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            start_new_session=True,
        )
        run.status = "running"
        run.log_line("$ " + " ".join(cmd) + "  (cwd=" + item["dir"] + ")")
        threading.Thread(target=pump_logs, args=(run,), daemon=True).start()
    except Exception as exc:
        run.status = "failed"
        run.log_line("spawn failed: %s" % exc)
        return 500, {"error": str(exc)}
    return 200, run_summary(run)


def stop_example(item_id):
    with STATE_LOCK:
        run = RUNS.get(item_id)
        if not run or run.proc is None or run.proc.poll() is not None:
            return 404, {"error": "not running"}
        proc = run.proc
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass

    def force():
        time.sleep(3)
        if proc.poll() is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    threading.Thread(target=force, daemon=True).start()
    run.status = "stopping"
    return 200, {"stopping": item_id}


def enter_example(item_id):
    run = RUNS.get(item_id)
    if not run:
        return 404, {"error": "未启动该示例"}
    if run.proc is None or run.proc.poll() is not None:
        return 409, {"error": "agent 进程已退出，请重新启动", "status": run.status}
    deadline = time.time() + 15
    while time.time() < deadline and not run.worker_ready and run.proc.poll() is None:
        time.sleep(0.5)
    if run.proc.poll() is not None:
        return 409, {"error": "agent 进程已退出，请重新启动", "status": run.status}
    note = ensure_room(run.room)
    with STATE_LOCK:
        run.room_note = note
    out = run_summary(run)
    out["roomUrl"] = "/rooms/" + quote(run.room, safe="")
    return 200, out


def run_summary(run):
    alive = run.proc is not None and run.proc.poll() is None
    return {
        "id": run.id,
        "room": run.room,
        "roomNote": run.room_note,
        "status": run.status,
        "alive": alive,
        "workerReady": run.worker_ready,
        "exitCode": run.exit_code,
        "started": run.started,
        "logs": list(run.logs)[-120:],
    }


PAGE_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>LiveKit Agents 示例控制台</title>
<style>
:root { color-scheme: dark; }
* { box-sizing: border-box; }
body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC", "Microsoft YaHei", sans-serif; background: #0b0f17; color: #e6edf3; }
header { padding: 20px 24px; border-bottom: 1px solid #1f2937; display: flex; flex-wrap: wrap; gap: 12px; align-items: center; justify-content: space-between; }
h1 { font-size: 20px; margin: 0; }
.sub { color: #8b98a9; font-size: 13px; margin-top: 4px; }
.toolbar { display: flex; gap: 8px; flex-wrap: wrap; padding: 16px 24px; }
input, select { background: #131a26; color: #e6edf3; border: 1px solid #263245; border-radius: 8px; padding: 9px 12px; font-size: 14px; }
input { flex: 1; min-width: 240px; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(360px, 1fr)); gap: 14px; padding: 0 24px 40px; }
.card { background: #111827; border: 1px solid #1f2937; border-radius: 12px; padding: 14px 16px; display: flex; flex-direction: column; gap: 8px; }
.card.running { border-color: #22c55e; }
.card.exited { border-color: #f59e0b; }
.title { font-weight: 600; font-size: 15px; display: flex; justify-content: space-between; gap: 8px; }
.cat { font-size: 11px; color: #93c5fd; background: #1e3a5f; border-radius: 999px; padding: 2px 8px; white-space: nowrap; }
.desc { color: #9aa7b8; font-size: 12.5px; line-height: 1.45; }
.meta { font-size: 11.5px; color: #7c8a9c; word-break: break-all; }
.tags { display: flex; flex-wrap: wrap; gap: 4px; }
.tag { font-size: 11px; background: #1b2433; color: #9fb0c7; border-radius: 6px; padding: 1px 6px; }
.keys { font-size: 11px; color: #fbbf24; }
.actions { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 4px; align-items: center; }
button { border: 0; border-radius: 8px; padding: 7px 12px; font-size: 13px; cursor: pointer; }
.start { background: #2563eb; color: white; }
.stop { background: #b91c1c; color: white; }
.link { background: #059669; color: white; text-decoration: none; padding: 7px 12px; border-radius: 8px; font-size: 13px; }
.status { font-size: 12px; color: #8b98a9; }
pre { background: #0a0e14; border: 1px solid #1f2937; border-radius: 8px; padding: 8px; max-height: 220px; overflow: auto; font-size: 11px; margin: 4px 0 0; white-space: pre-wrap; word-break: break-word; }
</style>
</head>
<body>
<header>
  <div>
    <h1>LiveKit Agents 示例控制台</h1>
    <div class="sub">python-agents-examples · 选择示例后按需启动对应 agent 进程</div>
  </div>
  <div class="sub" id="running-count">加载中…</div>
</header>
<div class="toolbar">
  <input id="search" placeholder="搜索名称、分类、标签、路径…">
  <select id="cat"><option value="">全部分类</option></select>
</div>
<div class="grid" id="grid"></div>
<script>
const API = '/pae/api';
let catalog = [];
let runs = {};
let openLogs = {};
const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function loadCatalog() {
  const r = await fetch(API + '/examples');
  catalog = await r.json();
  const cats = [...new Set(catalog.map(x => x.category))].sort();
  const sel = document.getElementById('cat');
  cats.forEach(c => { const o = document.createElement('option'); o.value = c; o.textContent = c; sel.appendChild(o); });
}
async function refreshStatus() {
  const r = await fetch(API + '/status');
  const data = await r.json();
  runs = data.runs || {};
  document.getElementById('running-count').textContent = '运行中 ' + (data.running || 0) + ' / 上限 ' + data.maxRunning + ' · 共 ' + catalog.length + ' 个示例';
  render();
}
async function act(kind, id) {
  const r = await fetch(API + '/' + kind + '?id=' + encodeURIComponent(id), { method: 'POST' });
  const j = await r.json();
  if (!r.ok) { alert(j.error || '操作失败'); }
  if (j.room) openLogs[id] = true;
  await refreshStatus();
}
function roomUrl(room) {
  return '/rooms/' + encodeURIComponent(room);
}
async function enterRoom(id) {
  const w = window.open('about:blank', '_blank');
  const r = await fetch(API + '/enter?id=' + encodeURIComponent(id), { method: 'POST' });
  const j = await r.json();
  if (!r.ok) { if (w) w.close(); alert(j.error || '无法进入房间'); await refreshStatus(); return; }
  const url = j.roomUrl || roomUrl(j.room);
  if (w) w.location = url; else location.href = url;
  await refreshStatus();
}
function render() {
  const q = document.getElementById('search').value.trim().toLowerCase();
  const cat = document.getElementById('cat').value;
  const grid = document.getElementById('grid');
  const filtered = catalog.filter(x => {
    if (cat && x.category !== cat) return false;
    if (!q) return true;
    return [x.title, x.category, x.path, x.description, (x.tags||[]).join(' ')].join(' ').toLowerCase().includes(q);
  });
  grid.innerHTML = '';
  for (const x of filtered) {
    const run = runs[x.id];
    const alive = run && run.alive;
    const card = document.createElement('div');
    card.className = 'card' + (alive ? ' running' : (run ? ' exited' : ''));
    card.innerHTML = `
      <div class="title"><span>${esc(x.title)}</span><span class="cat">${esc(x.category)}</span></div>
      <div class="desc">${esc(x.description || '（无描述）')}</div>
      <div class="meta">${esc(x.path)}</div>
      ${(x.tags||[]).length ? '<div class="tags">' + x.tags.map(t => '<span class="tag">' + esc(t) + '</span>').join('') + '</div>' : ''}
      ${(x.envKeys||[]).length ? '<div class="keys">可能需要的环境变量：' + x.envKeys.map(esc).join(', ') + '</div>' : ''}
      ${(x.envKeys||[]).length ? '<div class="meta">当前未配置任何第三方 key，启动后会因缺少对应 key 而报错或退出</div>' : ''}
      <div class="actions">
        ${alive ? `<button class="stop" onclick="act('stop','${esc(x.id)}')">停止</button>` : `<button class="start" onclick="act('start','${esc(x.id)}')">启动</button>`}
        ${alive && run.workerReady ? `<button class="link" onclick="enterRoom('${esc(x.id)}')">进入房间 ${esc(run.room)}</button>` : ''}
        ${run && alive && !run.workerReady ? `<span class="status">等待 worker 注册…</span>` : ''}
        ${run ? `<button class="start" style="background:#374151" onclick="toggleLogs('${esc(x.id)}')">${openLogs[x.id] ? '收起日志' : '查看日志'}</button>` : ''}
        <span class="status">${run ? esc(run.status) + (run.exitCode != null ? ' (' + run.exitCode + ')' : '') : '未运行'}</span>
      </div>
      ${run && openLogs[x.id] ? `<pre>${esc((run.logs || []).join('\\n'))}</pre>` : ''}
    `;
    grid.appendChild(card);
  }
}
function toggleLogs(id) { openLogs[id] = !openLogs[id]; render(); }
document.getElementById('search').addEventListener('input', render);
document.getElementById('cat').addEventListener('change', render);
(async () => { await loadCatalog(); await refreshStatus(); setInterval(refreshStatus, 3000); })();
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    server_version = "PAEConsole/1.0"

    def log_message(self, fmt, *args):  # quieter access log
        sys.stderr.write("%s %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def _route(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        if not (path == PREFIX or path.startswith(PREFIX + "/")):
            return None, path, query
        path = path[len(PREFIX):] or "/"
        return True, path, query

    def do_GET(self):
        ok, path, query = self._route()
        if ok is None:
            return self._send(404, "not found", "text/plain")
        if path in ("/", "/index.html"):
            return self._send(200, PAGE_HTML, "text/html; charset=utf-8")
        if path == "/api/examples":
            return self._json(200, CATALOG)
        if path == "/api/status":
            # 拿锁超时（如某次操作异常卡住）时返回 503，而不是让页面请求一直挂起
            if not STATE_LOCK.acquire(timeout=3):
                return self._json(503, {"error": "console busy", "running": 0, "maxRunning": MAX_RUNNING, "runs": {}})
            try:
                runs = {k: run_summary(v) for k, v in RUNS.items()}
            finally:
                STATE_LOCK.release()
            alive = sum(1 for r in runs.values() if r["alive"])
            return self._json(200, {"running": alive, "maxRunning": MAX_RUNNING, "runs": runs})
        if path == "/api/logs":
            rid = (query.get("id") or [""])[0]
            if not STATE_LOCK.acquire(timeout=3):
                return self._json(503, {"error": "console busy"})
            try:
                run = RUNS.get(rid)
                snap = run_summary(run) if run else None
            finally:
                STATE_LOCK.release()
            if snap is None:
                return self._json(404, {"error": "not found"})
            return self._json(200, snap)
        if path == "/healthz":
            return self._json(200, {"ok": True, "examples": len(CATALOG)})
        return self._json(404, {"error": "not found"})

    def do_POST(self):
        ok, path, query = self._route()
        if ok is None:
            return self._send(404, "not found", "text/plain")
        rid = (query.get("id") or [""])[0]
        if path == "/api/start":
            code, payload = start_example(rid)
            return self._json(code, payload)
        if path == "/api/stop":
            code, payload = stop_example(rid)
            return self._json(code, payload)
        if path == "/api/enter":
            code, payload = enter_example(rid)
            return self._json(code, payload)
        return self._json(404, {"error": "not found"})


def main():
    print("PAE console repo=%s examples=%d livekit=%s port=%d" % (REPO, len(CATALOG), AGENT_LIVEKIT_URL, PORT), flush=True)
    httpd = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    httpd.daemon_threads = True
    httpd.serve_forever()


if __name__ == "__main__":
    main()

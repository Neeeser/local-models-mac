"""One address for every local model: forwards each request to the model it names,
starting that model's server first and stopping others beyond `max_loaded`.

Run by `local-llm`; not meant to be started by hand. Standard library only.
"""
import http.client
import http.server
import json
import os
import signal
import socketserver
import subprocess
import sys
import threading
import time
import tomllib
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = json.loads(json.dumps(tomllib.load(open(os.path.join(ROOT, "models.toml"), "rb"))))
SETTINGS = CONFIG["settings"]
MODELS: dict = CONFIG["models"]
LOG_DIR = os.path.join(ROOT, "logs")
READY_TIMEOUT_S = 300
DRAIN_TIMEOUT_S = 1800  # how long a swap waits for requests to the outgoing model to finish


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


class Backend:
    def __init__(self, name: str, port: int):
        self.name, self.port, self.cfg = name, port, MODELS[name]
        self.proc: subprocess.Popen | None = None
        self.active = 0
        self.last_used = 0.0

    @property
    def served_id(self) -> str:
        return f"local/{self.name}"  # Splash wants owner/name IDs

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def ready(self) -> bool:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/v1/models", timeout=2) as r:
                return json.load(r)["data"][0]["id"] == self.served_id
        except Exception:  # not listening yet
            return False

    def start(self) -> None:
        c = self.cfg
        if c.get("engine", "splash") != "splash":
            raise RuntimeError(f"engine {c.get('engine')!r} is not supported yet")
        cmd = ["splash", "serve", "--model-dir", os.path.join(ROOT, c["weights"]), "--model", self.served_id,
               "--port", str(self.port), "--max-context", str(c["context"]),
               "--idle-release", SETTINGS.get("idle_release", "10m"),
               # Every model here is on disk already, so Splash never needs the Hugging Face Hub.
               "--offline"]
        if c.get("vision"):
            cmd += ["--mmproj", os.path.join(ROOT, c["vision"])]
        if c.get("effort"):
            # Requests that name no effort, such as the chat page on Auto, get this one.
            cmd += ["--default-reasoning-effort", c["effort"]]
        if c.get("draft"):
            cmd += ["--draft-model", os.path.join(ROOT, c["draft"])]
        cmd += c.get("args", [])
        log(f"starting {self.name} on port {self.port}")
        out = open(os.path.join(LOG_DIR, f"{self.name}.log"), "a")
        # Own process group, so stopping takes Splash's engine child down with it.
        self.proc = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     start_new_session=True)
        deadline = time.time() + READY_TIMEOUT_S
        while time.time() < deadline:
            if not self.alive():
                raise RuntimeError(f"{self.name} exited while starting; see logs/{self.name}.log")
            if self.ready():
                log(f"{self.name} ready")
                return
            time.sleep(1)
        self.stop()
        raise RuntimeError(f"{self.name} was not ready after {READY_TIMEOUT_S}s")

    def stop(self) -> None:
        if not self.alive():
            return
        log(f"stopping {self.name}")
        os.killpg(self.proc.pid, signal.SIGTERM)
        try:
            self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            os.killpg(self.proc.pid, signal.SIGKILL)
            self.proc.wait()


BACKENDS = {n: Backend(n, SETTINGS.get("backend_port", 8100) + i) for i, n in enumerate(MODELS)}
LOCK = threading.Condition()


def resolve(requested: str | None) -> str:
    if requested in BACKENDS:
        return requested
    if requested and requested.startswith("local/") and requested[6:] in BACKENDS:
        return requested[6:]
    loaded = [b for b in BACKENDS.values() if b.alive()]
    return max(loaded, key=lambda b: b.last_used).name if loaded else SETTINGS["default"]


def acquire(name: str) -> Backend:
    """Make `name` loaded and count one request against it."""
    b = BACKENDS[name]
    with LOCK:
        while True:
            if b.alive():
                b.active += 1
                b.last_used = time.time()
                return b
            loaded = sorted((x for x in BACKENDS.values() if x.alive()), key=lambda x: x.last_used)
            excess = len(loaded) + 1 - SETTINGS.get("max_loaded", 1)
            victims = loaded[:max(excess, 0)]
            if any(v.active for v in victims):
                log(f"{name} waits for requests to {[v.name for v in victims if v.active]} to finish")
                if not LOCK.wait(timeout=DRAIN_TIMEOUT_S):
                    raise RuntimeError("timed out waiting to swap models")
                continue
            for v in victims:
                v.stop()
            b.start()  # holds the lock while loading, so a second request waits instead of racing


def release(b: Backend) -> None:
    with LOCK:
        b.active -= 1
        b.last_used = time.time()
        LOCK.notify_all()


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def send_json(self, code: int, obj: dict) -> None:
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def refused(self) -> bool:
        # Only this Mac may use the router. Checking Host stops DNS rebinding, where another
        # site's page resolves its own name to 127.0.0.1; checking Origin stops other sites'
        # pages from posting here. Splash checks both too, but forward() replaces the Host
        # header, and /local/load never reaches Splash.
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
        origin = self.headers.get("Origin")
        local = ("127.0.0.1", "localhost", "::1")
        if host in local and (origin is None or origin.split("://", 1)[-1].rsplit(":", 1)[0] in local):
            return False
        self.send_json(403, {"error": "requests are accepted only from this Mac"})
        return True

    def do_GET(self):
        if self.refused():
            return
        if self.path.startswith("/v1/models"):
            return self.send_json(200, {"object": "list", "data": [
                {"id": n, "object": "model", "owned_by": "local", "context_length": m["context"],
                 "description": m.get("description", "")} for n, m in MODELS.items()]})
        if self.path.startswith("/local/status"):
            return self.send_json(200, {"loaded": [b.name for b in BACKENDS.values() if b.alive()],
                                        "active": {b.name: b.active for b in BACKENDS.values() if b.active}})
        self.forward(None)

    def do_POST(self):
        if self.refused():
            return
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path.startswith("/local/load"):
            name = resolve(json.loads(body or b"{}").get("model"))
            try:
                release(acquire(name))
            except Exception as exc:
                return self.send_json(503, {"error": str(exc)})
            return self.send_json(200, {"loaded": name})
        self.forward(body)

    def forward(self, body: bytes | None) -> None:
        payload = None
        if body:
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                payload = None
        name = resolve(payload.get("model") if isinstance(payload, dict) else None)
        try:
            b = acquire(name)
        except Exception as exc:
            return self.send_json(503, {"error": {"type": "local_llm_error", "message": str(exc)}})
        try:
            if isinstance(payload, dict) and "model" in payload:
                payload["model"] = b.served_id
                body = json.dumps(payload).encode()
            headers = {k: v for k, v in self.headers.items()
                       if k.lower() not in ("host", "content-length", "connection", "accept-encoding")}
            conn = http.client.HTTPConnection("127.0.0.1", b.port, timeout=3600)
            conn.request(self.command, self.path, body=body, headers=headers)
            resp = conn.getresponse()
            self.send_response(resp.status)
            for k, v in resp.getheaders():
                if k.lower() not in ("transfer-encoding", "connection", "content-length"):
                    self.send_header(k, v)
            self.send_header("Connection", "close")  # the body ends when this connection closes
            self.end_headers()
            while chunk := resp.read1(65536):
                self.wfile.write(chunk)
                self.wfile.flush()
            conn.close()
        except (BrokenPipeError, ConnectionResetError):
            pass  # the client went away mid-stream
        finally:
            release(b)


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def shutdown(*_):
    for b in BACKENDS.values():
        b.stop()
    sys.exit(0)


if __name__ == "__main__":
    os.makedirs(LOG_DIR, exist_ok=True)
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    log(f"router on 127.0.0.1:{SETTINGS['port']}, models: {', '.join(MODELS)}")
    Server(("127.0.0.1", SETTINGS["port"]), Handler).serve_forever()

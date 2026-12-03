import argparse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent
SLUG = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")

def gh(*args):
    proc = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=40)
    if proc.returncode:
        raise ValueError(proc.stderr.strip() or "GitHub CLI failed.")
    return proc.stdout

def items(params):
    kind = params.get("kind", "prs")
    state = params.get("state", "open")
    if kind not in ("prs", "issues") or state not in ("open", "closed", "all", "merged"):
        raise ValueError("Invalid list filters.")
    query = params.get("query", "").strip()[:150]
    limit = max(1, min(150, int(params.get("limit", 30))))
    repos = gh("api", "--hostname", "github.com", "--paginate",
               "user/repos?per_page=100&affiliation=owner,collaborator,organization_member",
               "--jq", ".[].full_name").splitlines()
    groups = []
    group = []
    for repo in filter(SLUG.fullmatch, repos):
        if group and sum(len(name) + 6 for name in group) + len(repo) + len(query) > 225:
            groups.append(group)
            group = []
        group.append(repo)
    if group:
        groups.append(group)

    def search(group):
        fields = "number,title,state,author,labels,updatedAt,repository"
        if kind == "prs":
            fields += ",isDraft"
        args = ["search", kind, "--limit", str(limit), "--sort", "updated", "--order", "desc", "--json", fields]
        if state == "merged" and kind == "prs":
            args += ["--merged"]
        elif state in ("open", "closed"):
            args += ["--state", state]
        for repo in group:
            args += ["--repo", repo]
        if query:
            args += ["--", query]
        allowed = {slug.casefold() for slug in group}
        return [row for row in json.loads(gh(*args))
                if row["repository"]["nameWithOwner"].casefold() in allowed]

    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = [row for batch in pool.map(search, groups) for row in batch]
    rows.sort(key=lambda row: row["updatedAt"], reverse=True)
    return {"items": rows[:limit], "repositories": sum(map(len, groups))}

class Panel(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
            self.send_error(403)
            return
        url = urlsplit(self.path)
        if url.path == "/items":
            if self.headers.get("X-GX-Panel") != "github":
                self.send_error(403)
                return
            try:
                body = items({key: values[-1] for key, values in parse_qs(url.query).items()})
                self.reply(200, "application/json", json.dumps(body).encode())
            except (ValueError, OSError, subprocess.TimeoutExpired) as error:
                self.reply(502, "application/json", json.dumps({"error": str(error)}).encode())
            return
        assets = {"/": ("index.html", "text/html"), "/workspace.css": ("workspace.css", "text/css"),
                  "/workspace.js": ("workspace.js", "text/javascript")}
        if url.path not in assets:
            self.send_error(404)
            return
        file, mime = assets[url.path]
        self.reply(200, mime, (ROOT / file).read_bytes())

    def reply(self, status, mime, body):
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

def mcp():
    for line in sys.stdin:
        try:
            request = json.loads(line)
            if "id" not in request:
                continue
            method = request.get("method")
            reply = {"jsonrpc": "2.0", "id": request["id"]}
            if method == "initialize":
                reply["result"] = {
                    "protocolVersion": request.get("params", {}).get("protocolVersion", "2024-11-05"),
                    "capabilities": {"tools": {}}, "serverInfo": {"name": "gx-github", "version": "1.0.0"},
                }
            elif method == "tools/list":
                reply["result"] = {"tools": []}
            elif method == "ping":
                reply["result"] = {}
            else:
                reply["error"] = {"code": -32601, "message": "Method not found"}
            print(json.dumps(reply), flush=True)
        except (ValueError, TypeError):
            continue

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--panel", type=int)
    args = parser.parse_args()
    if args.panel is None:
        mcp()
    else:
        ThreadingHTTPServer(("127.0.0.1", args.panel), Panel).serve_forever()

import argparse
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent
SLUG = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


class Cache:
    """Bounded TTL cache; concurrent requests for the same key share one load."""
    def __init__(self, ttl, capacity=128):
        self.ttl = ttl
        self.capacity = capacity
        self.values = OrderedDict()
        self.pending = {}
        self.lock = threading.Lock()
        self.generation = 0

    def get(self, key, load, refresh=False):
        with self.lock:
            generation = self.generation
            cached = self.values.get(key)
            if not refresh and cached and time.monotonic() - cached[0] < self.ttl:
                self.values.move_to_end(key)
                return cached[1]
            future = self.pending.get(key)
            owner = future is None
            if owner:
                future = self.pending[key] = Future()
        if not owner:
            return future.result()
        try:
            value = load()
        except BaseException as error:
            with self.lock:
                if self.pending.get(key) is future:
                    self.pending.pop(key, None)
            future.set_exception(error)
            raise
        with self.lock:
            if generation == self.generation:
                self.values[key] = (time.monotonic(), value)
                self.values.move_to_end(key)
                while len(self.values) > self.capacity:
                    self.values.popitem(last=False)
            if self.pending.get(key) is future:
                self.pending.pop(key, None)
        future.set_result(value)
        return value


    def clear(self):
        with self.lock:
            self.generation += 1
            self.values.clear()
            self.pending.clear()


REPOSITORIES = Cache(600, 1)
LISTS = Cache(120)
DETAILS = Cache(120)


def gh(*args):
    proc = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=40)
    if proc.returncode:
        raise ValueError(proc.stderr.strip() or "GitHub CLI failed.")
    return proc.stdout

def repositories(refresh=False):
    def load():
        names = gh("api", "--hostname", "github.com", "--paginate",
                   "user/repos?per_page=100&affiliation=owner,collaborator,organization_member",
                   "--jq", ".[].full_name").splitlines()
        return list(dict.fromkeys(name for name in names if SLUG.fullmatch(name)))
    return REPOSITORIES.get("github.com", load, refresh)


def items(params):
    kind = params.get("kind", "prs")
    state = params.get("state", "open")
    if kind not in ("prs", "issues") or state not in ("open", "closed", "all", "merged") or (kind == "issues" and state == "merged"):
        raise ValueError("Invalid list filters.")
    query = params.get("query", "").strip()[:150]
    limit = max(1, min(150, int(params.get("limit", 30))))
    refresh = params.get("refresh") == "1"
    return LISTS.get((kind, state, query, limit), lambda: search_items(kind, state, query, limit, refresh), refresh)


def search_items(kind, state, query, limit, refresh):
    # Repeated repo qualifiers are ORed by GitHub. One GraphQL search avoids
    # issuing dozens of REST searches against the shared 30/minute quota.
    repos = repositories(refresh)
    if not repos:
        return {"items": [], "repositories": 0}
    allowed = {repo.casefold() for repo in repos}
    terms = [*("repo:" + repo for repo in repos), "is:pr" if kind == "prs" else "is:issue", "sort:updated-desc"]
    if state != "all":
        terms.append("is:" + state)
    if query:
        terms.append(query)
    document = """query($q:String!,$count:Int!,$after:String){
      search(query:$q,type:ISSUE,first:$count,after:$after){
        pageInfo{hasNextPage endCursor}
        nodes{__typename
          ... on Issue{number title state updatedAt author{login} repository{nameWithOwner} labels(first:30){nodes{name}}}
          ... on PullRequest{number title state isDraft updatedAt author{login} repository{nameWithOwner} labels(first:30){nodes{name}}}
        }
      }
    }"""
    rows, cursor = [], None
    fetched = 0
    while fetched < limit:
        args = ["api", "graphql", "-f", "query=" + document, "-f", "q=" + " ".join(terms), "-F", "count=" + str(min(100, limit - fetched))]
        if cursor:
            args += ["-f", "after=" + cursor]
        result = json.loads(gh(*args))
        if result.get("errors"):
            raise ValueError("; ".join(error.get("message", "GitHub search failed.") for error in result["errors"]))
        page = result["data"]["search"]
        nodes = page.get("nodes") or []
        for row in nodes:
            if not row or row.get("__typename") != ("PullRequest" if kind == "prs" else "Issue"):
                continue
            if row["repository"]["nameWithOwner"].casefold() in allowed:
                row["labels"] = (row.get("labels") or {}).get("nodes", [])
                rows.append(row)
        fetched += len(nodes)
        next_cursor = page["pageInfo"].get("endCursor")
        if not nodes or not page["pageInfo"].get("hasNextPage") or not next_cursor or next_cursor == cursor:
            break
        cursor = next_cursor
    return {"items": rows[:limit], "repositories": len(repos)}


def identity(params):
    kind, repo = params.get("kind", ""), params.get("repo", "")
    number = str(params.get("number", ""))
    if kind not in ("prs", "issues") or not isinstance(repo, str) or not SLUG.fullmatch(repo) or not re.fullmatch(r"[1-9][0-9]{0,9}", number):
        raise ValueError("Invalid GitHub item.")
    return kind, repo, number


def detail(params):
    kind, repo, number = identity(params)
    def load():
        resource = "pulls" if kind == "prs" else "issues"
        data = json.loads(gh("api", "--hostname", "github.com", "-H", "Accept: application/vnd.github.full+json", f"repos/{repo}/{resource}/{number}"))
        return {"title": data["title"], "number": data["number"], "body": data.get("body") or "",
                "bodyHtml": data.get("body_html") or "",
                "state": "merged" if data.get("merged") else data["state"],
                "author": {"login": (data.get("user") or {}).get("login", "")},
                "labels": data.get("labels", []), "updatedAt": data["updated_at"],
                "repository": {"nameWithOwner": repo}, "isDraft": data.get("draft", False),
                "base": data.get("base", {}).get("ref"), "head": data.get("head", {}).get("ref"),
                "additions": data.get("additions"), "deletions": data.get("deletions"),
                "sha": data.get("head", {}).get("sha"), "mergeable": data.get("mergeable"),
                "mergeableState": data.get("mergeable_state"), "requestedReviewers": data.get("requested_reviewers", []),
                "comments": data.get("comments", 0)}
    return DETAILS.get((kind, repo.casefold(), number), load, params.get("refresh") == "1")


def api(path, method="GET", payload=None, paginate=False):
    args = ["gh", "api", "--hostname", "github.com", "-H", "Accept: application/vnd.github.full+json", path]
    if paginate:
        args += ["--paginate", "--slurp"]
    if method != "GET":
        args += ["--method", method, "--input", "-"]
    proc = subprocess.run(args, input=json.dumps(payload) if payload is not None else None,
                          capture_output=True, text=True, timeout=60)
    if proc.returncode:
        raise ValueError(proc.stderr.strip() or "GitHub request failed.")
    data = json.loads(proc.stdout) if proc.stdout.strip() else {}
    if paginate:
        return [row for page in data for row in page]
    return data


def context(params):
    kind, repo, number = identity(params)
    def load():
        jobs = {"comments": lambda: api(f"repos/{repo}/issues/{number}/comments?per_page=100", paginate=True),
                "repository": lambda: api(f"repos/{repo}"), "viewer": lambda: api("user")}
        if kind == "prs":
            pr = api(f"repos/{repo}/pulls/{number}")
            sha = pr["head"]["sha"]
            jobs.update({"reviews": lambda: api(f"repos/{repo}/pulls/{number}/reviews?per_page=100", paginate=True),
                         "commits": lambda: api(f"repos/{repo}/pulls/{number}/commits?per_page=100", paginate=True),
                         "checks": lambda: api(f"repos/{repo}/commits/{sha}/check-runs?per_page=100"),
                         "statuses": lambda: api(f"repos/{repo}/commits/{sha}/status")})
        def run(pair):
            key, task = pair
            try:
                return key, task()
            except (ValueError, OSError, subprocess.TimeoutExpired) as error:
                return key, {"error": str(error)}
        with ThreadPoolExecutor(max_workers=4) as pool:
            return dict(pool.map(run, jobs.items()))
    return DETAILS.get(("context", kind, repo, number), load, params.get("refresh") == "1")


def files(params):
    kind, repo, number = identity(params)
    if kind != "prs":
        raise ValueError("Only pull requests have changes.")
    page = int(params.get("page", "1"))
    if not 1 <= page <= 100:
        raise ValueError("Invalid page.")
    return DETAILS.get(("files", repo, number, page), lambda: api(f"repos/{repo}/pulls/{number}/files?per_page=30&page={page}"), params.get("refresh") == "1")


def text_field(params, name, required=False, limit=65000):
    value = params.get(name, "")
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ValueError(f"Enter a valid {name}.")
    return value


def mutate(params):
    action = params.get("action")
    repo = params.get("repo")
    if not isinstance(repo, str) or not SLUG.fullmatch(repo):
        raise ValueError("Choose a repository (owner/name).")
    if action in ("create_pr", "create_issue"):
        payload = {"title": text_field(params, "title", True, 256), "body": text_field(params, "body")}
        if action == "create_pr":
            payload.update({"head": text_field(params, "head", True, 255), "base": text_field(params, "base", True, 255), "draft": params.get("draft") is True})
        result = api(f"repos/{repo}/{'pulls' if action == 'create_pr' else 'issues'}", "POST", payload)
    else:
        kind, repo, number = identity(params)
        issue_path = f"repos/{repo}/issues/{number}"
        pr_path = f"repos/{repo}/pulls/{number}"
        if action == "comment":
            result = api(issue_path + "/comments", "POST", {"body": text_field(params, "body", True)})
        elif action in ("close", "reopen"):
            result = api(pr_path if kind == "prs" else issue_path, "PATCH", {"state": "closed" if action == "close" else "open"})
        elif action == "edit":
            result = api(pr_path if kind == "prs" else issue_path, "PATCH", {"title": text_field(params, "title", True, 256), "body": text_field(params, "body")})
        elif kind == "prs" and action in ("review", "merge"):
            sha = params.get("sha")
            if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40,64}", sha):
                raise ValueError("Refresh the pull request before continuing.")
            current = api(pr_path)
            if current["head"]["sha"] != sha:
                raise ValueError("New commits were pushed. Refresh and review the latest changes first.")
            if current["state"] != "open":
                raise ValueError("This pull request is no longer open.")
            if action == "merge":
                method = params.get("method", "squash")
                if method not in ("merge", "squash", "rebase") or current.get("draft"):
                    raise ValueError("Select an available merge method for a ready pull request.")
                result = api(pr_path + "/merge", "PUT", {"sha": sha, "merge_method": method})
                if not result.get("merged"):
                    raise ValueError(result.get("message", "GitHub could not merge this pull request."))
            else:
                event = params.get("event")
                if event not in ("APPROVE", "REQUEST_CHANGES", "COMMENT"):
                    raise ValueError("Choose a review type.")
                body = text_field(params, "body", event != "APPROVE")
                result = api(pr_path + "/reviews", "POST", {"event": event, "body": body, "commit_id": sha})
        elif kind == "prs" and action == "request_review":
            reviewers = text_field(params, "reviewers", True, 1000).split(",")
            reviewers = [login.strip() for login in reviewers if login.strip()]
            if not reviewers or any(not re.fullmatch(r"[A-Za-z0-9-]{1,39}", login) for login in reviewers):
                raise ValueError("Enter comma-separated GitHub usernames.")
            result = api(pr_path + "/requested_reviewers", "POST", {"reviewers": reviewers})
        else:
            raise ValueError("Unknown GitHub action.")
    LISTS.clear()
    DETAILS.clear()
    return {"ok": True, "number": result.get("number"), "url": result.get("html_url")}


def open_item(params):
    url = params.get("url")
    if url is None:
        kind, repo, number = identity(params)
        resource = "pull" if kind == "prs" else "issues"
        url = f"https://github.com/{repo}/{resource}/{number}"
    if not isinstance(url, str) or len(url) > 4096 or re.search(r"[\x00-\x20\x7f]", url):
        raise ValueError("Invalid link.")
    parsed = urlsplit(url)
    if parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Only web links can be opened.")
    if sys.platform == "win32":
        os.startfile(url)
    else:
        command = "open" if sys.platform == "darwin" else "xdg-open"
        process = subprocess.run([command, url], capture_output=True, text=True, timeout=10)
        if process.returncode:
            raise ValueError(process.stderr.strip() or "Couldn’t open the browser.")
    return {"opened": True}


class Panel(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
            self.send_error(403)
            return
        url = urlsplit(self.path)
        if url.path in ("/items", "/detail", "/context", "/files", "/repos"):
            if self.headers.get("X-GX-Panel") != "github":
                self.send_error(403)
                return
            try:
                load = {"/items": items, "/detail": detail, "/context": context, "/files": files,
                        "/repos": lambda _: {"repositories": repositories()}}[url.path]
                body = load({key: values[-1] for key, values in parse_qs(url.query).items()})
                self.reply(200, "application/json", json.dumps(body).encode())
            except (ValueError, OSError, subprocess.TimeoutExpired) as error:
                self.reply(502, "application/json", json.dumps({"error": str(error)}).encode())
            return
        assets = {"/": ("index.html", "text/html"), "/workspace.css": ("workspace.css", "text/css"),
                  "/workspace.js": ("workspace.js", "text/javascript"), "/features.js": ("features.js", "text/javascript")}
        if url.path not in assets:
            self.send_error(404)
            return
        file, mime = assets[url.path]
        self.reply(200, mime, (ROOT / file).read_bytes())

    def do_POST(self):
        # A custom header and exact host check keep other sites from using
        # this local endpoint to launch browser windows.
        if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}" or self.headers.get("X-GX-Panel") != "github":
            self.send_error(403)
            return
        if self.path not in ("/open", "/action"):
            self.send_error(404)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 300000:
                raise ValueError("Invalid request size.")
            params = json.loads(self.rfile.read(size))
            if not isinstance(params, dict):
                raise ValueError("Invalid request.")
            self.reply(200, "application/json", json.dumps((mutate if self.path == "/action" else open_item)(params)).encode())
        except (ValueError, OSError, subprocess.TimeoutExpired) as error:
            self.reply(400, "application/json", json.dumps({"error": str(error)}).encode())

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

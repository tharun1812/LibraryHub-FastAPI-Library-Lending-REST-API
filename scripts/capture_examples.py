"""Seed a demo database, start a real uvicorn server and record curl calls against it.

Writes reports/seed_facts.json (via the seed CLI) and reports/api_examples.md, which
build_readme.py pastes into the README. Needs `curl` on PATH. Run from the repo root:

    python scripts/capture_examples.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"
PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"
MEMBER = "member01@libraryhub.example.org"
LIBRARIAN = "librarian1@libraryhub.example.org"
PASSWORD = "libraryhub-demo"
NEW_MEMBER = "new.reader@example.org"
NEW_PASSWORD = "a-long-password"


def _shorten(value, max_items: int = 2):
    """Keep examples readable: long lists are cut to their first items, with a note."""
    if isinstance(value, dict):
        out = {k: _shorten(v, max_items) for k, v in value.items()}
        if isinstance(value.get("items"), list) and len(value["items"]) > max_items:
            out["items"].append(f"... {len(value['items']) - max_items} more items cut from this example")
        return out
    if isinstance(value, list):
        return [_shorten(v, max_items) for v in value[:max_items]]
    return value


class Recorder:
    def __init__(self, curl: str) -> None:
        self.curl = curl
        self.sections: list[str] = []
        self.tokens: dict[str, str] = {}

    def run(self, title: str, args: list[str], shown: str, keep_token: str | None = None) -> dict | list | None:
        """Run curl with real arguments; `shown` is the command as printed in the README (with $TOKEN)."""
        cmd = [self.curl, "-s", "-w", "\\nHTTP %{http_code}", *args]
        for name, token in self.tokens.items():
            cmd = [a.replace(f"${name}", token) for a in cmd]
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=True).stdout
        body, _, status = out.rpartition("\n")
        parsed = json.loads(body) if body.strip() else None
        if keep_token and parsed:
            self.tokens[keep_token] = parsed["access_token"]
            parsed = parsed | {"access_token": parsed["access_token"][:24] + "...(truncated)"}
        pretty = json.dumps(_shorten(parsed), indent=2) if parsed is not None else "(no body)"
        self.sections.append(f"**{title}**\n\n```bash\n{shown}\n```\n\n```text\n{status}\n{pretty}\n```\n")
        return parsed


def wait_for_server(proc: subprocess.Popen) -> None:
    for _ in range(100):
        if proc.poll() is not None:
            raise RuntimeError("server exited early")
        try:
            urllib.request.urlopen(f"{BASE}/health", timeout=1)
            return
        except OSError:
            time.sleep(0.2)
    raise RuntimeError("server did not become healthy")


def record(rec: Recorder) -> None:
    def login(email: str, token_name: str) -> None:
        password = NEW_PASSWORD if email == NEW_MEMBER else PASSWORD
        rec.run(f"Log in as {email.split('@')[0]} (OAuth2 password form, username = email)",
                ["-X", "POST", f"{BASE}/auth/login", "-d", f"username={email}", "-d", f"password={password}"],
                f"curl -s -X POST {BASE}/auth/login -d 'username={email}' -d 'password={password}'",
                keep_token=token_name)

    auth = ["-H", "Authorization: Bearer $TOKEN"]
    shown_auth = "-H \"Authorization: Bearer $TOKEN\""
    rec.run("Health check (no auth)", [f"{BASE}/health"], f"curl -s {BASE}/health")
    rec.run("Register a new member (role is always member)",
            ["-X", "POST", f"{BASE}/auth/register", "-H", "Content-Type: application/json",
             "-d", json.dumps({"email": "New.Reader@example.org", "full_name": "New Reader",
                               "password": NEW_PASSWORD})],
            f"curl -s -X POST {BASE}/auth/register -H 'Content-Type: application/json' "
            "-d '{\"email\": \"New.Reader@example.org\", \"full_name\": \"New Reader\", "
            "\"password\": \"a-long-password\"}'")
    rec.run("Wrong password: same 401 as an unknown email",
            ["-X", "POST", f"{BASE}/auth/login", "-d", f"username={MEMBER}", "-d", "password=wrong"],
            f"curl -s -X POST {BASE}/auth/login -d 'username={MEMBER}' -d 'password=wrong'")
    login(NEW_MEMBER, "TOKEN")
    rec.run("Search the catalogue",
            [*auth, f"{BASE}/books?q=steinbeck&sort=year"],
            f"curl -s {shown_auth} '{BASE}/books?q=steinbeck&sort=year'")
    books = rec.run("Only books with a copy on the shelf, newest first, page of 2",
                    [*auth, f"{BASE}/books?available_only=true&sort=year&order=desc&limit=2"],
                    f"curl -s {shown_auth} '{BASE}/books?available_only=true&sort=year&order=desc&limit=2'")
    book_id = books["items"][0]["id"]
    loan = rec.run("Borrow a book",
                   ["-X", "POST", *auth, "-H", "Content-Type: application/json", f"{BASE}/loans",
                    "-d", json.dumps({"book_id": book_id})],
                   f"curl -s -X POST {shown_auth} -H 'Content-Type: application/json' {BASE}/loans "
                   f"-d '{{\"book_id\": {book_id}}}'")
    if loan and "id" in loan:
        rec.run("Renew it", ["-X", "POST", *auth, f"{BASE}/loans/{loan['id']}/renew"],
                f"curl -s -X POST {shown_auth} {BASE}/loans/{loan['id']}/renew")
    rec.run("Borrowing the same book again is refused",
            ["-X", "POST", *auth, "-H", "Content-Type: application/json", f"{BASE}/loans",
             "-d", json.dumps({"book_id": book_id})],
            f"curl -s -X POST {shown_auth} -H 'Content-Type: application/json' {BASE}/loans "
            f"-d '{{\"book_id\": {book_id}}}'")
    rec.run("Members cannot read reports (403)", [*auth, f"{BASE}/reports/summary"],
            f"curl -s {shown_auth} {BASE}/reports/summary")
    rec.run("Validation error format", [*auth, f"{BASE}/books?limit=500"],
            f"curl -s {shown_auth} '{BASE}/books?limit=500'")
    login(MEMBER, "TOKEN")
    rec.run("A seeded member's fines (from the simulated history)", [*auth, f"{BASE}/fines"],
            f"curl -s {shown_auth} {BASE}/fines")
    login(LIBRARIAN, "TOKEN")
    rec.run("Library summary (staff)", [*auth, f"{BASE}/reports/summary"],
            f"curl -s {shown_auth} {BASE}/reports/summary")
    rec.run("Most borrowed in the last 30 days (staff)", [*auth, f"{BASE}/reports/popular?days=30&limit=3"],
            f"curl -s {shown_auth} '{BASE}/reports/popular?days=30&limit=3'")
    rec.run("Hold queue (staff view of waiting holds)", [*auth, f"{BASE}/holds?status=waiting"],
            f"curl -s {shown_auth} '{BASE}/holds?status=waiting'")


def main() -> None:
    curl = shutil.which("curl")
    if curl is None:
        sys.exit("curl is required on PATH")
    REPORTS.mkdir(exist_ok=True)
    # ignore_cleanup_errors: Windows can keep the SQLite file locked for a moment after the server stops.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        db_url = f"sqlite:///{Path(tmp, 'demo.db').as_posix()}"
        env = os.environ | {"DATABASE_URL": db_url, "LIBRARYHUB_SECRET": "capture-examples-secret-0123456789"}
        subprocess.run([sys.executable, "-m", "libraryhub.seed", "--reset", "--database-url", db_url,
                        "--facts", str(REPORTS / "seed_facts.json")], check=True, env=env, timeout=300)
        server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "--factory", "libraryhub.main:create_app", "--port", str(PORT),
             "--log-level", "warning"], env=env)
        try:
            wait_for_server(server)
            rec = Recorder(curl)
            record(rec)
        finally:
            server.terminate()
            server.wait(timeout=10)
    header = ("Captured by `scripts/capture_examples.py` from a real uvicorn server on a freshly seeded "
              f"database, on port {PORT} (the server's default port is 8000). `$TOKEN` stands for the `access_token` returned by the login call above it; "
              "long lists are cut to two items.\n\n")
    out = REPORTS / "api_examples.md"
    tmp_out = out.with_suffix(".tmp")
    tmp_out.write_text(header + "\n".join(rec.sections), encoding="utf-8", newline="\n")
    tmp_out.replace(out)
    print(f"wrote {out.relative_to(ROOT)} ({len(rec.sections)} calls)")


if __name__ == "__main__":
    main()

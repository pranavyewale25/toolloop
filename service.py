from __future__ import annotations

import json
import os
import sqlite3
import sys
import urllib.error
import urllib.request
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).parent
SERVICE = (sys.argv[1] if len(sys.argv) > 1 else os.environ.get("SERVICE", "gateway")).lower()
PORT = int(os.environ.get("PORT", "8080"))
DATABASE = os.environ.get("DATABASE", str(ROOT / f"{SERVICE}.sqlite3"))
CATALOG_URL = os.environ.get("CATALOG_URL", "http://127.0.0.1:8081").rstrip("/")
GATEWAY_TARGETS = {"catalog": os.environ.get("CATALOG_URL", "http://catalog:8081"),
                   "reservations": os.environ.get("RESERVATIONS_URL", "http://reservations:8082"),
                   "repairs": os.environ.get("REPAIRS_URL", "http://repairs:8083")}


def connect() -> sqlite3.Connection:
    db = sqlite3.connect(DATABASE, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA journal_mode=WAL")
    return db


def init_db() -> None:
    Path(DATABASE).parent.mkdir(parents=True, exist_ok=True)
    with connect() as db:
        if SERVICE == "catalog":
            db.execute("CREATE TABLE IF NOT EXISTS tools (id INTEGER PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', condition TEXT NOT NULL DEFAULT 'ready' CHECK(condition IN ('ready','maintenance')), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
            if db.execute("SELECT COUNT(*) FROM tools").fetchone()[0] == 0:
                db.executemany("INSERT INTO tools(name,category,description) VALUES(?,?,?)", [
                    ("Cordless drill", "Power tools", "18V drill with two batteries and charger"),
                    ("Circular saw", "Power tools", "7¼ inch saw; blade guard checked"),
                    ("Garden fork", "Garden", "Four-tine digging fork"),
                    ("Folding hand truck", "Moving", "150 kg capacity; folds flat")])
        elif SERVICE == "reservations":
            db.execute("CREATE TABLE IF NOT EXISTS reservations (id INTEGER PRIMARY KEY, tool_id INTEGER NOT NULL, tool_name TEXT NOT NULL, member_name TEXT NOT NULL, start_date TEXT NOT NULL, end_date TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','cancelled')), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
        elif SERVICE == "repairs":
            db.execute("CREATE TABLE IF NOT EXISTS repairs (id INTEGER PRIMARY KEY, tool_id INTEGER NOT NULL, tool_name TEXT NOT NULL, issue TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','in_progress','resolved')), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")


def validate_dates(start: str, end: str) -> tuple[date, date]:
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
    except (TypeError, ValueError) as error:
        raise ValueError("Dates must use YYYY-MM-DD format.") from error
    if first < date.today():
        raise ValueError("Start date cannot be in the past.")
    if last < first:
        raise ValueError("End date must be the same day or after the start date.")
    if (last - first).days > 30:
        raise ValueError("A reservation can be at most 31 calendar days.")
    return first, last


def overlaps(existing_start: str, existing_end: str, requested_start: str, requested_end: str) -> bool:
    return existing_start <= requested_end and requested_start <= existing_end


def request_json(url: str, method: str = "GET", payload: dict | None = None) -> tuple[int, bytes]:
    data = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.read(2_000_000)
    except urllib.error.HTTPError as error:
        return error.code, error.read(2_000_000)


class Handler(BaseHTTPRequestHandler):
    def reply(self, status: int, data: bytes, content_type: str = "application/json; charset=utf-8") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def json(self, status: int, value: dict | list) -> None:
        self.reply(status, json.dumps(value).encode())

    def body(self) -> dict:
        size = int(self.headers.get("Content-Length", "0"))
        if size <= 0 or size > 32_000:
            raise ValueError("Request body is empty or too large (32 KB limit).")
        value = json.loads(self.rfile.read(size))
        if not isinstance(value, dict):
            raise ValueError("Request body must be a JSON object.")
        return value

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == "/health":
            self.json(200, {"service": SERVICE, "status": "ok"})
            return
        if SERVICE == "gateway" and path == "/":
            self.reply(200, (ROOT / "static" / "index.html").read_bytes(), "text/html; charset=utf-8")
            return
        if SERVICE == "gateway" and path.startswith("/static/"):
            name = Path(path.removeprefix("/static/")).name
            target = ROOT / "static" / name
            if target.is_file():
                self.reply(200, target.read_bytes(), "text/css; charset=utf-8" if name.endswith(".css") else "text/javascript; charset=utf-8")
            else:
                self.json(404, {"error": "Not found"})
            return
        if SERVICE == "gateway" and path.startswith("/api/"):
            parts = path.split("/", 3)
            if len(parts) < 3 or parts[2] not in GATEWAY_TARGETS:
                self.json(404, {"error": "Unknown API route"})
                return
            destination = GATEWAY_TARGETS[parts[2]].rstrip("/") + ("/" + parts[3] if len(parts) == 4 else "")
            self.forward(destination)
            return
        if SERVICE in {"catalog", "reservations", "repairs"} and path in {f"/{SERVICE}", "/tools", "/reservations", "/repairs"}:
            table = {"catalog": "tools", "reservations": "reservations", "repairs": "repairs"}[SERVICE]
            with connect() as db:
                rows = [dict(row) for row in db.execute(f"SELECT * FROM {table} ORDER BY id DESC")]
            self.json(200, rows)
            return
        if SERVICE == "catalog" and path.startswith("/tools/"):
            tool_id = path.rsplit("/", 1)[-1]
            with connect() as db:
                row = db.execute("SELECT * FROM tools WHERE id=?", (tool_id,)).fetchone()
            self.json(200 if row else 404, dict(row) if row else {"error": "Tool not found."})
            return
        self.json(404, {"error": "Not found"})

    def forward(self, destination: str, method: str = "GET", payload: dict | None = None) -> None:
        try:
            status, data = request_json(destination, method, payload)
            self.reply(status, data)
        except (OSError, urllib.error.URLError, TimeoutError) as error:
            self.json(502, {"error": f"Service unavailable: {error}"})

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        if SERVICE == "gateway":
            parts = path.split("/", 3)
            if len(parts) < 3 or parts[1] != "api" or parts[2] not in GATEWAY_TARGETS:
                self.json(404, {"error": "Unknown API route"})
                return
            try:
                data = self.body()
            except (ValueError, json.JSONDecodeError) as error:
                self.json(400, {"error": str(error)})
                return
            suffix = "/" + parts[3] if len(parts) == 4 else ""
            self.forward(GATEWAY_TARGETS[parts[2]].rstrip("/") + suffix, "POST", data)
            return
        try:
            payload = self.body()
            if SERVICE == "catalog" and path == "/tools":
                name = str(payload.get("name", "")).strip()
                category = str(payload.get("category", "")).strip()
                description = str(payload.get("description", "")).strip()
                if not name or not category or len(name) > 100 or len(category) > 60 or len(description) > 500:
                    raise ValueError("Name and category are required; keep fields within their length limits.")
                with connect() as db:
                    cursor = db.execute("INSERT INTO tools(name,category,description) VALUES(?,?,?)", (name, category, description))
                    item = dict(db.execute("SELECT * FROM tools WHERE id=?", (cursor.lastrowid,)).fetchone())
                self.json(201, item)
                return
            if SERVICE == "reservations" and path == "/reservations":
                tool_id = int(payload.get("tool_id", 0))
                member = str(payload.get("member_name", "")).strip()
                start, end = str(payload.get("start_date", "")), str(payload.get("end_date", ""))
                validate_dates(start, end)
                if not member or len(member) > 100:
                    raise ValueError("Member name is required and must be under 100 characters.")
                status, raw_tool = request_json(f"{CATALOG_URL}/tools")
                if status >= 400:
                    self.json(502, {"error": "Catalog service is unavailable."})
                    return
                tools = json.loads(raw_tool)
                tool = next((item for item in tools if item["id"] == tool_id), None)
                if tool is None:
                    self.json(404, {"error": "Tool not found."})
                    return
                if tool["condition"] != "ready":
                    self.json(409, {"error": "This tool is marked for maintenance."})
                    return
                with connect() as db:
                    db.execute("BEGIN IMMEDIATE")
                    existing = db.execute("SELECT start_date,end_date FROM reservations WHERE tool_id=? AND status='active'", (tool_id,)).fetchall()
                    if any(overlaps(row[0], row[1], start, end) for row in existing):
                        self.json(409, {"error": "Those dates overlap an existing reservation."})
                        return
                    cursor = db.execute("INSERT INTO reservations(tool_id,tool_name,member_name,start_date,end_date) VALUES(?,?,?,?,?)", (tool_id, tool["name"], member, start, end))
                    result = dict(db.execute("SELECT * FROM reservations WHERE id=?", (cursor.lastrowid,)).fetchone())
                self.json(201, result)
                return
            if SERVICE == "repairs" and path == "/repairs":
                tool_id = int(payload.get("tool_id", 0))
                issue = str(payload.get("issue", "")).strip()
                if tool_id <= 0 or not issue or len(issue) > 1000:
                    raise ValueError("A valid tool ID and an issue under 1,000 characters are required.")
                status, raw_tool = request_json(f"{CATALOG_URL}/tools")
                tools = json.loads(raw_tool) if status < 400 else []
                tool = next((item for item in tools if item["id"] == tool_id), None)
                if not tool:
                    self.json(404, {"error": "Tool not found."})
                    return
                with connect() as db:
                    cursor = db.execute("INSERT INTO repairs(tool_id,tool_name,issue) VALUES(?,?,?)", (tool_id, tool["name"], issue))
                    result = dict(db.execute("SELECT * FROM repairs WHERE id=?", (cursor.lastrowid,)).fetchone())
                update_status, _ = request_json(f"{CATALOG_URL}/tools/{tool_id}", "PATCH", {"condition": "maintenance"})
                if update_status >= 400:
                    self.json(502, {"error": "Repair saved but catalog status update failed. Retry by marking the tool for maintenance."})
                    return
                self.json(201, result)
                return
            self.json(404, {"error": "Not found"})
        except (ValueError, TypeError, json.JSONDecodeError) as error:
            self.json(400, {"error": str(error)})
        except sqlite3.Error as error:
            self.json(500, {"error": f"Database error: {error}"})

    def do_PATCH(self) -> None:
        path = urlsplit(self.path).path
        if SERVICE == "gateway":
            parts = path.split("/", 3)
            if len(parts) < 3 or parts[1] != "api" or parts[2] not in GATEWAY_TARGETS:
                self.json(404, {"error": "Unknown API route"})
                return
            try:
                data = self.body()
            except (ValueError, json.JSONDecodeError) as error:
                self.json(400, {"error": str(error)})
                return
            suffix = "/" + parts[3] if len(parts) == 4 else ""
            self.forward(GATEWAY_TARGETS[parts[2]].rstrip("/") + suffix, "PATCH", data)
            return
        try:
            payload = self.body()
            if SERVICE == "catalog" and path.startswith("/tools/"):
                tool_id = int(path.rsplit("/", 1)[-1])
                condition = payload.get("condition")
                if condition not in {"ready", "maintenance"}:
                    raise ValueError("Condition must be ready or maintenance.")
                with connect() as db:
                    cursor = db.execute("UPDATE tools SET condition=? WHERE id=?", (condition, tool_id))
                    row = db.execute("SELECT * FROM tools WHERE id=?", (tool_id,)).fetchone()
                self.json(200 if cursor.rowcount else 404, dict(row) if row else {"error": "Tool not found."})
                return
            if SERVICE == "reservations" and path.startswith("/reservations/"):
                reservation_id = int(path.rsplit("/", 1)[-1])
                with connect() as db:
                    cursor = db.execute("UPDATE reservations SET status='cancelled' WHERE id=? AND status='active'", (reservation_id,))
                    if cursor.rowcount == 0:
                        self.json(404, {"error": "Active reservation not found."})
                    else:
                        self.json(200, dict(db.execute("SELECT * FROM reservations WHERE id=?", (reservation_id,)).fetchone()))
                return
            if SERVICE == "repairs" and path.startswith("/repairs/"):
                repair_id = int(path.rsplit("/", 1)[-1])
                state = payload.get("status")
                if state not in {"open", "in_progress", "resolved"}:
                    raise ValueError("Status must be open, in_progress, or resolved.")
                with connect() as db:
                    cursor = db.execute("UPDATE repairs SET status=? WHERE id=?", (state, repair_id))
                    if cursor.rowcount == 0:
                        self.json(404, {"error": "Repair ticket not found."})
                    else:
                        item = dict(db.execute("SELECT * FROM repairs WHERE id=?", (repair_id,)).fetchone())
                        if state == "resolved":
                            open_count = db.execute("SELECT COUNT(*) FROM repairs WHERE tool_id=? AND status!='resolved'", (item["tool_id"],)).fetchone()[0]
                            if open_count == 0:
                                update_status, _ = request_json(f"{CATALOG_URL}/tools/{item['tool_id']}", "PATCH", {"condition": "ready"})
                                if update_status >= 400:
                                    self.json(502, {"error": "Ticket resolved, but catalog status update failed."})
                                    return
                        self.json(200, item)
                return
            self.json(404, {"error": "Not found"})
        except (ValueError, TypeError, json.JSONDecodeError) as error:
            self.json(400, {"error": str(error)})
        except sqlite3.Error as error:
            self.json(500, {"error": f"Database error: {error}"})

    def log_message(self, fmt: str, *args: object) -> None:
        print("[%s] %s" % (self.log_date_time_string(), fmt % args))


if __name__ == "__main__":
    init_db()
    print(f"ToolLoop {SERVICE} service listening on :{PORT}")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()

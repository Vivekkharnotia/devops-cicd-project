"""Snippet API: save code snippets and find them by tag or text.

Storage is SQLite (one file, survives restarts). Tags live in their own table with an index,
so a tag lookup is an indexed join instead of a scan over every snippet.
"""
from __future__ import annotations

import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from flask import Flask, g, jsonify, request

# Version shown by /health: set by the CI image build, or the commit Render deployed.
VERSION = next((v[:7] for v in (os.environ.get("APP_VERSION"), os.environ.get("RENDER_GIT_COMMIT")) if v and v != "dev"), "dev")
STARTED = time.time()

SCHEMA = """
CREATE TABLE IF NOT EXISTS snippets (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT NOT NULL,
    code       TEXT NOT NULL,
    language   TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE TABLE IF NOT EXISTS snippet_tags (
    snippet_id INTEGER NOT NULL REFERENCES snippets(id) ON DELETE CASCADE,
    tag        TEXT NOT NULL,
    PRIMARY KEY (snippet_id, tag)
);
CREATE INDEX IF NOT EXISTS idx_tag ON snippet_tags(tag);
"""

SAMPLES = [
    {"title": "Binary search", "language": "python", "tags": ["python", "dsa"],
     "code": "def bs(a, x):\n    lo, hi = 0, len(a) - 1\n    while lo <= hi:\n        mid = (lo + hi) // 2\n"
             "        if a[mid] == x:\n            return mid\n        lo, hi = (mid + 1, hi) if a[mid] < x else (lo, mid - 1)\n"
             "    return -1"},
    {"title": "Multi-stage Docker build", "language": "dockerfile", "tags": ["docker", "devops"],
     "code": "FROM python:3.12-slim AS build\nRUN pip wheel -r requirements.txt -w /wheels\n\n"
             "FROM python:3.12-slim\nCOPY --from=build /wheels /wheels\nRUN pip install /wheels/*"},
    {"title": "Retry with exponential backoff", "language": "python", "tags": ["python", "reliability"],
     "code": "for attempt in range(5):\n    try:\n        return call()\n    except TransientError:\n"
             "        time.sleep(2 ** attempt)"},
]

MAX_TITLE, MAX_CODE, MAX_TAGS, MAX_TAG = 120, 20_000, 10, 30


def validate(data, partial: bool = False):
    """Return (clean_fields, error_message)."""
    if not isinstance(data, dict):
        return None, "Body must be a JSON object"
    out = {}
    for field, limit in (("title", MAX_TITLE), ("code", MAX_CODE)):
        if field in data:
            value = data[field]
            if not isinstance(value, str) or not value.strip():
                return None, f"'{field}' must be a non-empty string"
            if len(value) > limit:
                return None, f"'{field}' is longer than {limit} characters"
            out[field] = value.strip() if field == "title" else value
        elif not partial:
            return None, f"'{field}' is required"
    if "language" in data:
        if not isinstance(data["language"], str) or len(data["language"]) > MAX_TAG:
            return None, "'language' must be a short string"
        out["language"] = data["language"].strip().lower()
    if "tags" in data:
        tags = data["tags"]
        if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
            return None, "'tags' must be a list of strings"
        tags = sorted({t.strip().lower() for t in tags if t.strip()})
        if len(tags) > MAX_TAGS or any(len(t) > MAX_TAG for t in tags):
            return None, f"At most {MAX_TAGS} tags of up to {MAX_TAG} characters"
        out["tags"] = tags
    elif not partial:
        out["tags"] = []
    return out, None


def create_app(db_path: str | None = None, seed: bool | None = None) -> Flask:
    app = Flask(__name__)
    app.json.sort_keys = False
    db_path = db_path or os.environ.get("DB_PATH", str(Path(os.environ.get("DATA_DIR", ".")) / "snippets.db"))
    seed = (os.environ.get("SEED_SAMPLES", "1") == "1") if seed is None else seed

    def connect() -> sqlite3.Connection:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def db() -> sqlite3.Connection:
        if "db" not in g:
            g.db = connect()
        return g.db

    @app.teardown_appcontext
    def close_db(_exc):
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    with closing(connect()) as conn, conn:
        conn.executescript(SCHEMA)
        if seed and conn.execute("SELECT COUNT(*) FROM snippets").fetchone()[0] == 0:
            for s in SAMPLES:
                cur = conn.execute("INSERT INTO snippets (title, code, language) VALUES (?, ?, ?)",
                                   (s["title"], s["code"], s["language"]))
                conn.executemany("INSERT INTO snippet_tags VALUES (?, ?)", [(cur.lastrowid, t) for t in s["tags"]])

    def load(ids: list[int]) -> list[dict]:
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        rows = db().execute(f"SELECT * FROM snippets WHERE id IN ({marks}) ORDER BY id", ids).fetchall()
        tags: dict[int, list[str]] = {}
        for r in db().execute(f"SELECT snippet_id, tag FROM snippet_tags WHERE snippet_id IN ({marks}) ORDER BY tag", ids):
            tags.setdefault(r["snippet_id"], []).append(r["tag"])
        return [{"id": r["id"], "title": r["title"], "language": r["language"], "tags": tags.get(r["id"], []),
                 "code": r["code"], "created_at": r["created_at"]} for r in rows]

    def error(message: str, status: int):
        return jsonify({"error": message}), status

    @app.errorhandler(404)
    def not_found(_e):
        return error("Not found", 404)

    @app.errorhandler(405)
    def not_allowed(_e):
        return error("Method not allowed", 405)

    @app.get("/health")
    def health():
        db().execute("SELECT 1")
        return jsonify({"status": "ok", "version": VERSION, "uptime_s": round(time.time() - STARTED)})

    @app.get("/snippets")
    def list_snippets():
        tag = (request.args.get("tag") or "").strip().lower()
        q = (request.args.get("q") or "").strip()
        try:
            limit = min(max(int(request.args.get("limit", 50)), 1), 100)
        except ValueError:
            return error("'limit' must be a number", 400)
        sql, args = "SELECT DISTINCT s.id FROM snippets s", []
        if tag:
            sql += " JOIN snippet_tags t ON t.snippet_id = s.id AND t.tag = ?"
            args.append(tag)
        if q:
            sql += " WHERE s.title LIKE ? OR s.code LIKE ?"
            args += [f"%{q}%", f"%{q}%"]
        sql += " ORDER BY s.id LIMIT ?"
        args.append(limit)
        return jsonify(load([r[0] for r in db().execute(sql, args)]))

    @app.post("/snippets")
    def create_snippet():
        data, err = validate(request.get_json(silent=True))
        if err:
            return error(err, 400)
        conn = db()
        cur = conn.execute("INSERT INTO snippets (title, code, language) VALUES (?, ?, ?)",
                           (data["title"], data["code"], data.get("language", "")))
        conn.executemany("INSERT INTO snippet_tags VALUES (?, ?)", [(cur.lastrowid, t) for t in data["tags"]])
        conn.commit()
        return jsonify(load([cur.lastrowid])[0]), 201, {"Location": f"/snippets/{cur.lastrowid}"}

    @app.get("/snippets/<int:sid>")
    def get_snippet(sid: int):
        found = load([sid])
        return jsonify(found[0]) if found else error("Not found", 404)

    @app.patch("/snippets/<int:sid>")
    def update_snippet(sid: int):
        if not load([sid]):
            return error("Not found", 404)
        data, err = validate(request.get_json(silent=True), partial=True)
        if err:
            return error(err, 400)
        conn = db()
        fields = {k: v for k, v in data.items() if k in ("title", "code", "language")}
        if fields:
            conn.execute(f"UPDATE snippets SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
                         [*fields.values(), sid])
        if "tags" in data:
            conn.execute("DELETE FROM snippet_tags WHERE snippet_id = ?", (sid,))
            conn.executemany("INSERT INTO snippet_tags VALUES (?, ?)", [(sid, t) for t in data["tags"]])
        conn.commit()
        return jsonify(load([sid])[0])

    @app.delete("/snippets/<int:sid>")
    def delete_snippet(sid: int):
        conn = db()
        if conn.execute("DELETE FROM snippets WHERE id = ?", (sid,)).rowcount == 0:
            return error("Not found", 404)
        conn.commit()
        return "", 204

    @app.get("/tags")
    def tags():
        rows = db().execute("SELECT tag, COUNT(*) AS n FROM snippet_tags GROUP BY tag ORDER BY n DESC, tag").fetchall()
        return jsonify({r["tag"]: r["n"] for r in rows})

    @app.get("/")
    def home():
        return HOME.replace("{version}", VERSION)

    return app


HOME = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Snippet API</title><style>
body{margin:0;background:#0b0b0d;color:#ecebe7;font:15px/1.6 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
main{max-width:760px;margin:0 auto;padding:48px 20px}h1{font-size:28px;margin:0 0 4px}a{color:#19c3e6}
.m{color:#8d8b86}table{border-collapse:collapse;width:100%;margin:18px 0}td{padding:7px 10px;border-top:1px solid #222}
td:first-child{color:#3ee08f;width:70px}pre{background:#141417;border:1px solid #222;padding:14px;overflow:auto;border-radius:8px}
</style></head><body><main>
<h1>Snippet API</h1><p class="m">Flask · SQLite · Docker · GitHub Actions CI/CD → Render · version {version}</p>
<table>
<tr><td>GET</td><td><a href="/health">/health</a> liveness + deployed version</td></tr>
<tr><td>GET</td><td><a href="/snippets">/snippets</a> list · <a href="/snippets?tag=python">?tag=python</a> · <a href="/snippets?q=docker">?q=docker</a></td></tr>
<tr><td>POST</td><td>/snippets create <span class="m">{title, code, language?, tags?}</span></td></tr>
<tr><td>GET</td><td><a href="/snippets/1">/snippets/&lt;id&gt;</a></td></tr>
<tr><td>PATCH</td><td>/snippets/&lt;id&gt; update any field</td></tr>
<tr><td>DELETE</td><td>/snippets/&lt;id&gt;</td></tr>
<tr><td>GET</td><td><a href="/tags">/tags</a> tag counts</td></tr>
</table>
<pre>curl -X POST $URL/snippets -H "Content-Type: application/json" \\
  -d '{"title":"Hello","code":"print(1)","tags":["python"]}'</pre>
<p class="m">Source and pipeline: <a href="https://github.com/Vivekkharnotia/devops-cicd-project">github.com/Vivekkharnotia/devops-cicd-project</a></p>
</main></body></html>"""


if __name__ == "__main__":
    create_app().run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))

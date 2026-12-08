"""Project-scoped SQLite storage: FTS5 + vector RAG, evidence ledger, memory, and audit logs."""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import threading
import urllib.parse
from array import array
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_text(text: str) -> str:
    trans = str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'", "–": "-", "—": "-", "…": "..."})
    return re.sub(r"\s+", " ", (text or "").translate(trans)).strip().lower()


def base_domain(url: str) -> str:
    host = urllib.parse.urlparse(url).netloc.lower().split("@")[-1].split(":")[0]
    if not host:
        return ""
    labels = host.split(".")
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in ("co", "com", "org", "ac", "gov", "edu", "net"):
        return ".".join(labels[-3:])
    return ".".join(labels[-2:]) if len(labels) >= 2 else host


def chunk_text(text: str, size: int = 900, overlap: int = 120) -> list[str]:
    cleaned = re.sub(r"[ \t]+", " ", text or "").strip()
    if not cleaned:
        return []
    paras = [p.strip() for p in re.split(r"\n\s*\n", cleaned) if p.strip()]
    chunks: list[str] = []
    cur = ""
    for p in paras:
        while len(p) > size:
            cut = p.rfind(". ", 0, size)
            cut = cut + 1 if cut > size * 0.5 else size
            piece, p = p[:cut].strip(), p[cut:].strip()
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(piece)
        if len(cur) + len(p) + 2 <= size:
            cur = (cur + "\n\n" + p).strip()
        else:
            if cur:
                chunks.append(cur)
            cur = p
    if cur:
        chunks.append(cur)
    if overlap <= 0:
        return chunks
    return [(chunks[i - 1][-overlap:] + " " + c) if i else c for i, c in enumerate(chunks)]


def parse_refs(source_ids: str) -> list[str]:
    refs: list[str] = []
    for token in re.split(r"[,\s;]+", (source_ids or "").strip()):
        if not token:
            continue
        refs.append(token.upper() if re.fullmatch(r"[sS]\d+", token) else token)
    return list(dict.fromkeys(refs))


class ProjectStore:
    """Thread-safe project-scoped SQLite database with FTS5 + vector hybrid retrieval."""

    def __init__(self, db_path: Path, embed_fn: Optional[Callable[[list[str]], Optional[list[list[float]]]]] = None):
        self.db_path = db_path
        self.embed_fn = embed_fn
        self.lock = threading.RLock()
        self.db = sqlite3.connect(str(db_path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self._vec_cache: Optional[tuple[list[dict[str, Any]], Optional[np.ndarray]]] = None
        self._init_schema()

    def close(self) -> None:
        with self.lock:
            self.db.close()

    def _init_schema(self) -> None:
        with self.lock:
            self.db.executescript(
                """
                PRAGMA journal_mode=WAL;
                PRAGMA foreign_keys=ON;

                CREATE TABLE IF NOT EXISTS docs (
                    sid INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    source TEXT NOT NULL,
                    url TEXT NOT NULL DEFAULT '',
                    sha TEXT NOT NULL UNIQUE,
                    added_at TEXT NOT NULL,
                    chars INTEGER NOT NULL,
                    text TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS chunks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sid INTEGER NOT NULL REFERENCES docs(sid) ON DELETE CASCADE,
                    idx INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    emb BLOB
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
                    text,
                    content='chunks',
                    content_rowid='id',
                    tokenize='porter unicode61'
                );

                CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
                    INSERT INTO chunks_fts(rowid, text) VALUES (new.id, new.text);
                END;

                CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
                    INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES('delete', old.id, old.text);
                END;

                CREATE TRIGGER IF NOT EXISTS chunks_au AFTER UPDATE ON chunks BEGIN
                    INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES('delete', old.id, old.text);
                    INSERT INTO chunks_fts(rowid, text) VALUES (new.id, new.text);
                END;

                CREATE TABLE IF NOT EXISTS findings (
                    fid INTEGER PRIMARY KEY AUTOINCREMENT,
                    claim TEXT NOT NULL,
                    refs_json TEXT NOT NULL,
                    quote TEXT NOT NULL DEFAULT '',
                    quote_ok INTEGER NOT NULL DEFAULT 0,
                    confidence TEXT NOT NULL DEFAULT 'medium',
                    status TEXT NOT NULL DEFAULT 'unverified',
                    note TEXT NOT NULL DEFAULT '',
                    author TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS facts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL DEFAULT 'note',
                    tags TEXT NOT NULL DEFAULT '',
                    author TEXT NOT NULL,
                    text TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS lessons (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    role TEXT NOT NULL,
                    text TEXT NOT NULL,
                    norm_text TEXT NOT NULL,
                    source TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(role, norm_text)
                );

                CREATE TABLE IF NOT EXISTS runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    objective TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'running',
                    rounds INTEGER NOT NULL DEFAULT 0,
                    failures INTEGER NOT NULL DEFAULT 0,
                    net_requests INTEGER NOT NULL DEFAULT 0,
                    duration_sec REAL NOT NULL DEFAULT 0,
                    summary TEXT NOT NULL DEFAULT '',
                    rating INTEGER,
                    rating_note TEXT NOT NULL DEFAULT '',
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    completion_tokens INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS run_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
                    ts TEXT NOT NULL,
                    role TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    category TEXT NOT NULL,
                    target TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT ''
                );
                """
            )
            for col_sql in (
                "ALTER TABLE runs ADD COLUMN prompt_tokens INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE runs ADD COLUMN completion_tokens INTEGER NOT NULL DEFAULT 0",
            ):
                try:
                    self.db.execute(col_sql)
                except sqlite3.OperationalError:
                    pass
            self.db.commit()

    # ------------------------------------------------------------------
    # Sources & Hybrid RAG
    # ------------------------------------------------------------------
    def add_doc(self, title: str, source: str, url: str, text: str) -> tuple[int, int, bool, bool]:
        sha = hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest()
        with self.lock:
            row = self.db.execute("SELECT sid FROM docs WHERE sha=?", (sha,)).fetchone()
            if row:
                return int(row["sid"]), 0, False, True
            cur = self.db.execute(
                "INSERT INTO docs(title, source, url, sha, added_at, chars, text) VALUES(?,?,?,?,?,?,?)",
                (title, source, url, sha, utc_now(), len(text), text),
            )
            sid = int(cur.lastrowid)
            pieces = chunk_text(text)
            vecs = self.embed_fn(pieces) if (self.embed_fn and pieces) else None
            for idx, piece in enumerate(pieces):
                blob = array("f", vecs[idx]).tobytes() if (vecs and idx < len(vecs)) else None
                self.db.execute(
                    "INSERT INTO chunks(sid, idx, text, emb) VALUES(?,?,?,?)",
                    (sid, idx, piece, blob),
                )
            self.db.commit()
            self._vec_cache = None
            return sid, len(pieces), bool(vecs), False

    def reindex_embeddings(self) -> tuple[int, int]:
        if not self.embed_fn:
            return 0, 0
        with self.lock:
            rows = self.db.execute("SELECT id, text FROM chunks WHERE emb IS NULL").fetchall()
            done = 0
            for i in range(0, len(rows), 24):
                batch = rows[i : i + 24]
                vecs = self.embed_fn([r["text"] for r in batch])
                if not vecs:
                    break
                for row, vec in zip(batch, vecs):
                    self.db.execute(
                        "UPDATE chunks SET emb=? WHERE id=?",
                        (array("f", vec).tobytes(), row["id"]),
                    )
                    done += 1
            self.db.commit()
            self._vec_cache = None
            return done, len(rows)

    def get_doc(self, sid: int, include_text: bool = False) -> Optional[dict[str, Any]]:
        cols = "sid, title, source, url, added_at, chars" + (", text" if include_text else "")
        with self.lock:
            row = self.db.execute(f"SELECT {cols} FROM docs WHERE sid=?", (sid,)).fetchone()
        return dict(row) if row else None

    def get_doc_text(self, sid: int) -> str:
        with self.lock:
            row = self.db.execute("SELECT text FROM docs WHERE sid=?", (sid,)).fetchone()
        return row["text"] if row else ""

    def list_docs(self) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.db.execute(
                "SELECT sid, title, source, url, added_at, chars FROM docs ORDER BY sid"
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_doc(self, sid: int) -> bool:
        with self.lock:
            cur = self.db.execute("DELETE FROM docs WHERE sid=?", (sid,))
            self.db.commit()
            self._vec_cache = None
            return cur.rowcount > 0

    def _load_vec_cache(self) -> tuple[list[dict[str, Any]], Optional[np.ndarray]]:
        if self._vec_cache is None:
            rows = self.db.execute(
                "SELECT id, sid, idx, text, emb FROM chunks WHERE emb IS NOT NULL"
            ).fetchall()
            items: list[dict[str, Any]] = []
            vecs: list[np.ndarray] = []
            for r in rows:
                arr = np.frombuffer(r["emb"], dtype=np.float32)
                norm = float(np.linalg.norm(arr)) or 1.0
                vecs.append(arr / norm)
                items.append({"id": r["id"], "sid": r["sid"], "idx": r["idx"], "text": r["text"]})
            mat = np.vstack(vecs) if vecs else None
            self._vec_cache = (items, mat)
        return self._vec_cache

    def search_chunks(self, query: str, k: int = 6) -> tuple[list[dict[str, Any]], str]:
        tokens = [t for t in re.findall(r"[A-Za-z0-9_]+", query) if len(t) > 1]
        if not tokens:
            return [], "empty_query"
        with self.lock:
            total_chunks = self.db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
            if total_chunks == 0:
                return [], "empty"

            fts_expr = " OR ".join(f'"{t}"' for t in tokens[:16])
            kw_rows = self.db.execute(
                """
                SELECT c.id, c.sid, c.idx, c.text, bm25(chunks_fts) AS rank
                FROM chunks_fts
                JOIN chunks c ON c.id = chunks_fts.rowid
                WHERE chunks_fts MATCH ?
                ORDER BY rank
                LIMIT 40
                """,
                (fts_expr,),
            ).fetchall()

            scores: dict[int, float] = {}
            by_id: dict[int, dict[str, Any]] = {}
            for r_idx, row in enumerate(kw_rows):
                cid = int(row["id"])
                by_id[cid] = {
                    "id": cid,
                    "sid": int(row["sid"]),
                    "idx": int(row["idx"]),
                    "text": row["text"],
                    "cosine": None,
                }
                scores[cid] = scores.get(cid, 0.0) + 1.0 / (60.0 + r_idx)

            mode = "fts5"
            items, mat = self._load_vec_cache()
            if mat is not None and self.embed_fn:
                q_vecs = self.embed_fn([query])
                if q_vecs:
                    mode = "hybrid (fts5 + vector)"
                    qv = np.array(q_vecs[0], dtype=np.float32)
                    qv = qv / (float(np.linalg.norm(qv)) or 1.0)
                    sims = mat @ qv
                    order = np.argsort(-sims)[:40]
                    for r_idx, pos in enumerate(order):
                        it = items[int(pos)]
                        cid = int(it["id"])
                        sim = float(sims[int(pos)])
                        if cid not in by_id:
                            by_id[cid] = {
                                "id": cid,
                                "sid": int(it["sid"]),
                                "idx": int(it["idx"]),
                                "text": it["text"],
                                "cosine": sim,
                            }
                        else:
                            by_id[cid]["cosine"] = sim
                        scores[cid] = scores.get(cid, 0.0) + 1.0 / (60.0 + r_idx)

            ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)[:k]
            docs_map = {d["sid"]: d for d in self.list_docs()}
            out: list[dict[str, Any]] = []
            for cid, score in ranked:
                item = dict(by_id[cid])
                item["rrf_score"] = round(score, 5)
                item["doc"] = docs_map.get(item["sid"], {})
                out.append(item)
            return out, mode

    # ------------------------------------------------------------------
    # Evidence & Findings Ledger
    # ------------------------------------------------------------------
    def ref_domain(self, ref: str) -> str:
        if re.fullmatch(r"S\d+", ref):
            d = self.get_doc(int(ref[1:]))
            if d and d["url"]:
                return base_domain(d["url"]) or f"source:{ref}"
            return f"local:{ref}"
        return base_domain(ref) or ref

    def add_finding(
        self,
        claim: str,
        source_ids: str,
        quote: str = "",
        confidence: str = "medium",
        author: str = "Engineer",
        finding_id: int = 0,
    ) -> dict[str, Any]:
        refs = parse_refs(source_ids)
        if not refs:
            raise ValueError("source_ids is required (e.g. 'S1, S2' or URLs).")
        conf = (confidence or "medium").strip().lower()
        if conf not in ("low", "medium", "high"):
            raise ValueError("confidence must be low, medium, or high.")

        for ref in refs:
            if re.fullmatch(r"S\d+", ref):
                if not self.get_doc(int(ref[1:])):
                    raise ValueError(f"{ref} does not exist in this project's library.")
            elif not ref.lower().startswith(("http://", "https://")):
                raise ValueError(f"Invalid reference '{ref}': must be S# or http(s) URL.")

        clean_quote = quote.strip().strip('"').strip("'")
        quote_ok = False
        if clean_quote:
            lib_refs = [r for r in refs if re.fullmatch(r"S\d+", r)]
            if not lib_refs:
                raise ValueError("Quotes can only be verified against indexed library sources (S#).")
            norm_q = normalize_text(clean_quote)
            quote_ok = any(norm_q in normalize_text(self.get_doc_text(int(r[1:]))) for r in lib_refs)
            if not quote_ok:
                raise ValueError(f"Quote mismatch: exact text not found in {', '.join(lib_refs)}.")

        with self.lock:
            now = utc_now()
            if finding_id:
                existing = self.get_finding(finding_id)
                if not existing:
                    raise ValueError(f"Finding F{finding_id} does not exist.")
                merged_refs = existing["refs"] + [r for r in refs if r not in existing["refs"]]
                merged_quote = (existing["quote"] + " | " + clean_quote).strip(" |") if clean_quote else existing["quote"]
                merged_qok = bool(existing["quote_ok"] or quote_ok)
                new_status = "unverified" if existing["status"] == "needs_more_sources" else existing["status"]
                self.db.execute(
                    """
                    UPDATE findings
                    SET refs_json=?, quote=?, quote_ok=?, status=?, updated_at=?
                    WHERE fid=?
                    """,
                    (json.dumps(merged_refs), merged_quote, int(merged_qok), new_status, now, finding_id),
                )
                self.db.commit()
                return self.get_finding(finding_id)  # type: ignore[return-value]

            if not (claim or "").strip():
                raise ValueError("claim is required when creating a new finding.")
            cur = self.db.execute(
                """
                INSERT INTO findings(claim, refs_json, quote, quote_ok, confidence, status, note, author, created_at, updated_at)
                VALUES(?,?,?,?,?,'unverified','',?,?,?)
                """,
                (claim.strip(), json.dumps(refs), clean_quote, int(quote_ok), conf, author, now, now),
            )
            self.db.commit()
            return self.get_finding(int(cur.lastrowid))  # type: ignore[return-value]

    def _row_to_finding(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["refs"] = json.loads(d.pop("refs_json") or "[]")
        d["quote_ok"] = bool(d["quote_ok"])
        d["domains"] = sorted({self.ref_domain(r) for r in d["refs"]})
        return d

    def get_finding(self, fid: int) -> Optional[dict[str, Any]]:
        with self.lock:
            row = self.db.execute("SELECT * FROM findings WHERE fid=?", (fid,)).fetchone()
        return self._row_to_finding(row) if row else None

    def list_findings(self, status: Optional[str] = None) -> list[dict[str, Any]]:
        with self.lock:
            if status:
                rows = self.db.execute(
                    "SELECT * FROM findings WHERE status=? ORDER BY fid", (status,)
                ).fetchall()
            else:
                rows = self.db.execute("SELECT * FROM findings ORDER BY fid").fetchall()
        return [self._row_to_finding(r) for r in rows]

    def verify_finding(self, fid: int, verdict: str, note: str, require_multi_domain: bool = True) -> dict[str, Any]:
        v = (verdict or "").strip().lower()
        if v not in ("verified", "disputed", "needs_more_sources", "unverified"):
            raise ValueError("verdict must be verified, disputed, needs_more_sources, or unverified.")
        if not (note or "").strip():
            raise ValueError("A concise note explaining the verification ruling is required.")
        finding = self.get_finding(fid)
        if not finding:
            raise ValueError(f"Finding F{fid} does not exist.")
        if v == "verified":
            if require_multi_domain and len(finding["domains"]) < 2:
                raise ValueError(
                    f"Cannot mark F{fid} verified: only {len(finding['domains'])} independent domain(s) "
                    f"({', '.join(finding['domains'])}). At least 2 independent domains are required."
                )
            if not finding["quote_ok"]:
                raise ValueError(f"Cannot mark F{fid} verified: missing a verbatim verified quote.")
        with self.lock:
            self.db.execute(
                "UPDATE findings SET status=?, note=?, updated_at=? WHERE fid=?",
                (v, note.strip(), utc_now(), fid),
            )
            self.db.commit()
        return self.get_finding(fid)  # type: ignore[return-value]

    # ------------------------------------------------------------------
    # Project Memory & Lessons
    # ------------------------------------------------------------------
    def add_fact(self, author: str, text: str, kind: str = "note", tags: str = "") -> int:
        with self.lock:
            cur = self.db.execute(
                "INSERT INTO facts(kind, tags, author, text, created_at) VALUES(?,?,?,?,?)",
                (kind.strip() or "note", tags.strip(), author, text.strip(), utc_now()),
            )
            self.db.commit()
            return int(cur.lastrowid)

    def delete_fact(self, fact_id: int) -> bool:
        with self.lock:
            cur = self.db.execute("DELETE FROM facts WHERE id=?", (fact_id,))
            self.db.commit()
            return cur.rowcount > 0

    def search_facts(self, query: str = "", limit: int = 10) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.db.execute("SELECT * FROM facts ORDER BY id DESC").fetchall()
        all_facts = [dict(r) for r in rows]
        if not (query or "").strip():
            return all_facts[:limit]
        q_words = set(re.findall(r"\w+", query.lower()))
        scored: list[tuple[int, int, dict[str, Any]]] = []
        for idx, f in enumerate(all_facts):
            hay = set(re.findall(r"\w+", f"{f['text']} {f['tags']} {f['kind']}".lower()))
            overlap = len(q_words & hay)
            if overlap > 0:
                scored.append((overlap, -idx, f))
        scored.sort(reverse=True)
        return [item[2] for item in scored[:limit]]

    def add_lesson(self, role: str, text: str, source: str) -> Optional[int]:
        clean = text.strip()
        if not clean:
            return None
        norm = normalize_text(clean)
        with self.lock:
            try:
                cur = self.db.execute(
                    "INSERT INTO lessons(role, text, norm_text, source, created_at) VALUES(?,?,?,?,?)",
                    (role, clean, norm, source, utc_now()),
                )
                self.db.commit()
                return int(cur.lastrowid)
            except sqlite3.IntegrityError:
                return None

    def list_lessons(self, role: Optional[str] = None, limit: int = 12) -> list[dict[str, Any]]:
        with self.lock:
            if role:
                rows = self.db.execute(
                    "SELECT id, role, text, source, created_at FROM lessons WHERE role=? ORDER BY id DESC LIMIT ?",
                    (role, limit),
                ).fetchall()
            else:
                rows = self.db.execute(
                    "SELECT id, role, text, source, created_at FROM lessons ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def delete_lesson(self, lesson_id: int) -> bool:
        with self.lock:
            cur = self.db.execute("DELETE FROM lessons WHERE id=?", (lesson_id,))
            self.db.commit()
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Runs & Audit Trail
    # ------------------------------------------------------------------
    def create_run(self, objective: str, mode: str) -> int:
        with self.lock:
            cur = self.db.execute(
                "INSERT INTO runs(objective, mode, status, created_at) VALUES(?,?, 'running', ?)",
                (objective.strip(), mode, utc_now()),
            )
            self.db.commit()
            return int(cur.lastrowid)

    def finish_run(
        self,
        run_id: int,
        status: str,
        rounds: int,
        failures: int,
        net_requests: int,
        duration_sec: float,
        summary: str = "",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
    ) -> None:
        with self.lock:
            self.db.execute(
                """
                UPDATE runs
                SET status=?, rounds=?, failures=?, net_requests=?, duration_sec=?, summary=?, prompt_tokens=?, completion_tokens=?
                WHERE id=?
                """,
                (
                    status,
                    rounds,
                    failures,
                    net_requests,
                    round(duration_sec, 2),
                    summary,
                    int(prompt_tokens),
                    int(completion_tokens),
                    run_id,
                ),
            )
            self.db.commit()

    def add_run_event(self, run_id: int, role: str, event_type: str, payload: dict[str, Any]) -> None:
        with self.lock:
            self.db.execute(
                "INSERT INTO run_events(run_id, ts, role, event_type, payload_json) VALUES(?,?,?,?,?)",
                (run_id, utc_now(), role, event_type, json.dumps(payload, ensure_ascii=False, default=str)),
            )
            self.db.commit()

    def list_runs(self, limit: int = 25) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def get_run(self, run_id: int) -> Optional[dict[str, Any]]:
        with self.lock:
            row = self.db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        return dict(row) if row else None

    def rate_run(self, run_id: int, rating: int, note: str = "") -> dict[str, Any]:
        score = int(rating)
        if score < 1 or score > 5:
            raise ValueError("Rating must be between 1 and 5.")
        with self.lock:
            cur = self.db.execute(
                "UPDATE runs SET rating=?, rating_note=? WHERE id=?",
                (score, (note or "").strip()[:500], run_id),
            )
            self.db.commit()
            if cur.rowcount == 0:
                raise ValueError(f"Run #{run_id} does not exist.")
        return self.get_run(run_id)  # type: ignore[return-value]

    def get_run_events(self, run_id: int) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.db.execute(
                "SELECT id, ts, role, event_type, payload_json FROM run_events WHERE run_id=? ORDER BY id",
                (run_id,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["payload"] = json.loads(d.pop("payload_json") or "{}")
            out.append(d)
        return out

    def log_audit(self, actor: str, category: str, target: str, outcome: str, detail: str = "") -> None:
        with self.lock:
            self.db.execute(
                "INSERT INTO audit_log(ts, actor, category, target, outcome, detail) VALUES(?,?,?,?,?,?)",
                (utc_now(), actor, category, target[:300], outcome[:200], detail[:1000]),
            )
            self.db.commit()

    def list_audit(self, limit: int = 50, category: Optional[str] = None) -> list[dict[str, Any]]:
        with self.lock:
            if category:
                rows = self.db.execute(
                    "SELECT * FROM audit_log WHERE category=? ORDER BY id DESC LIMIT ?",
                    (category, limit),
                ).fetchall()
            else:
                rows = self.db.execute(
                    "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
        return [dict(r) for r in rows]

    def stats(self) -> dict[str, Any]:
        with self.lock:
            docs_n = self.db.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
            chunks_n = self.db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
            facts_n = self.db.execute("SELECT COUNT(*) FROM facts").fetchone()[0]
            lessons_n = self.db.execute("SELECT COUNT(*) FROM lessons").fetchone()[0]
            runs_n = self.db.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
            f_rows = self.db.execute("SELECT status, COUNT(*) as c FROM findings GROUP BY status").fetchall()
        f_counts = {r["status"]: r["c"] for r in f_rows}
        return {
            "docs": docs_n,
            "chunks": chunks_n,
            "facts": facts_n,
            "lessons": lessons_n,
            "runs": runs_n,
            "findings": {
                "total": sum(f_counts.values()),
                "verified": f_counts.get("verified", 0),
                "unverified": f_counts.get("unverified", 0),
                "needs_more_sources": f_counts.get("needs_more_sources", 0),
                "disputed": f_counts.get("disputed", 0),
            },
        }

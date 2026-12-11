"""
SQLite-backed DatabaseService with strict relational rules, targeted B-Tree indexes,
user/RBAC storage, spend-cap logs, audit logs, and keyset cursor pagination.
"""
import base64
import json
import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from app.config import settings

logger = logging.getLogger(__name__)

_DB_PATH: Path = settings.FAISS_INDEX_PATH.parent / "lemma.db"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _encode_cursor(created_at: str, row_id: str | int) -> str:
    raw = json.dumps({"c": created_at, "i": str(row_id)}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _decode_cursor(cursor: str | None) -> tuple[str, str] | None:
    if not cursor:
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
        data = json.loads(raw)
        c = str(data["c"])
        i = str(data["i"])
        return c, i
    except Exception:
        return None


@contextmanager
def _sqlite_connection():
    """Context manager yielding a hardened sqlite3 connection with foreign keys & WAL enabled."""
    conn = sqlite3.connect(str(_DB_PATH), check_same_thread=False, timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


class DatabaseService:
    """Manages SQLite database connections, schema rules, indexes, and queries."""

    @staticmethod
    @contextmanager
    def get_connection():
        with _sqlite_connection() as conn:
            yield conn

    @classmethod
    def initialize_db(cls) -> None:
        """Creates tables, relational constraints, and targeted search indexes."""
        _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        with _sqlite_connection() as conn:
            cursor = conn.cursor()

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    author TEXT,
                    source TEXT
                );
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS sentences (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    document_id TEXT NOT NULL,
                    sentence_index INTEGER NOT NULL CHECK(sentence_index >= 0),
                    text TEXT NOT NULL,
                    embedding TEXT,
                    UNIQUE(document_id, sentence_index),
                    FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE
                );
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'user' CHECK(role IN ('user', 'admin')),
                    is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0, 1)),
                    created_at TEXT NOT NULL
                );
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS analysis_jobs (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('pending', 'processing', 'completed', 'failed')),
                    plagiarism_score REAL NOT NULL DEFAULT 0.0 CHECK(plagiarism_score >= 0.0 AND plagiarism_score <= 1.0),
                    char_count INTEGER NOT NULL DEFAULT 0 CHECK(char_count >= 0),
                    sentence_count INTEGER NOT NULL DEFAULT 0 CHECK(sentence_count >= 0),
                    result_json TEXT,
                    error_message TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
                );
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS usage_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    endpoint TEXT NOT NULL,
                    units INTEGER NOT NULL DEFAULT 1 CHECK(units >= 0),
                    estimated_cost_usd REAL NOT NULL DEFAULT 0.0 CHECK(estimated_cost_usd >= 0.0),
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
                );
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT,
                    action TEXT NOT NULL,
                    resource TEXT,
                    ip_address TEXT,
                    status_code INTEGER,
                    created_at TEXT NOT NULL
                );
            """)

            # Targeted B-Tree indexes on most-searched & cursor-paginated columns
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_sentences_doc_idx ON sentences(document_id, sentence_index);"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_jobs_user_cursor ON analysis_jobs(user_id, created_at DESC, id DESC);"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_jobs_global_cursor ON analysis_jobs(created_at DESC, id DESC);"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_usage_user_date ON usage_logs(user_id, created_at DESC);"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_usage_date ON usage_logs(created_at DESC);"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_audit_cursor ON audit_logs(created_at DESC, id DESC);"
            )

        logger.info(f"[DB-SQLite] Database initialized with rules & indexes at {_DB_PATH}")

    @classmethod
    def clear_db(cls) -> None:
        """Clears reference corpus tables (used by test suite)."""
        with _sqlite_connection() as conn:
            conn.execute("DELETE FROM sentences;")
            conn.execute("DELETE FROM documents;")

    @classmethod
    def clear_all_tables(cls) -> None:
        """Clears all tables in dependency-safe order (used by test suite)."""
        with _sqlite_connection() as conn:
            conn.execute("DELETE FROM audit_logs;")
            conn.execute("DELETE FROM usage_logs;")
            conn.execute("DELETE FROM analysis_jobs;")
            conn.execute("DELETE FROM sentences;")
            conn.execute("DELETE FROM documents;")
            conn.execute("DELETE FROM users;")

    @classmethod
    def get_sentence_count(cls) -> int:
        with _sqlite_connection() as conn:
            row = conn.execute("SELECT COUNT(*) FROM sentences;").fetchone()
            return row[0] if row else 0

    @classmethod
    def insert_reference_document(cls, doc_id: str, title: str, author: str, source: str) -> None:
        with _sqlite_connection() as conn:
            conn.execute(
                """INSERT OR REPLACE INTO documents (id, title, author, source)
                   VALUES (?, ?, ?, ?);""",
                (doc_id, title, author, source),
            )

    @classmethod
    def insert_reference_sentences(cls, sentences: list[dict]) -> None:
        with _sqlite_connection() as conn:
            data = [
                (
                    s["document_id"],
                    s["sentence_index"],
                    s["text"],
                    json.dumps(s["embedding"]) if s.get("embedding") is not None else None,
                )
                for s in sentences
            ]
            conn.executemany(
                """INSERT OR IGNORE INTO sentences (document_id, sentence_index, text, embedding)
                   VALUES (?, ?, ?, ?);""",
                data,
            )

    @classmethod
    def get_sentence_by_faiss_id(cls, sentence_id: int) -> dict | None:
        with _sqlite_connection() as conn:
            row = conn.execute(
                """
                SELECT s.text AS sentence_text, s.document_id, d.title, d.author, d.source
                FROM sentences s
                JOIN documents d ON s.document_id = d.id
                WHERE s.id = ?;
                """,
                (sentence_id,),
            ).fetchone()
            if row:
                return {
                    "text": row["sentence_text"],
                    "doc_id": row["document_id"],
                    "doc_title": row["title"],
                    "doc_author": row["author"],
                    "doc_source": row["source"],
                }
            return None

    @classmethod
    def get_all_sentences_with_embeddings(cls, job_id: str = None) -> list[dict]:
        with _sqlite_connection() as conn:
            if job_id:
                rows = conn.execute(
                    """
                    SELECT s.id, s.document_id, s.sentence_index, s.text, s.embedding,
                           d.title, d.author, d.source
                    FROM sentences s
                    JOIN documents d ON s.document_id = d.id
                    WHERE s.document_id LIKE 'ref_%' OR s.document_id LIKE ?
                    ORDER BY s.id ASC;
                    """,
                    (f"job_{job_id}_%",),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT s.id, s.document_id, s.sentence_index, s.text, s.embedding,
                           d.title, d.author, d.source
                    FROM sentences s
                    JOIN documents d ON s.document_id = d.id
                    ORDER BY s.id ASC;
                    """
                ).fetchall()

            return [
                {
                    "id": row["id"],
                    "document_id": row["document_id"],
                    "sentence_index": row["sentence_index"],
                    "text": row["text"],
                    "embedding": json.loads(row["embedding"]) if row["embedding"] else None,
                    "title": row["title"],
                    "author": row["author"],
                    "source": row["source"],
                }
                for row in rows
            ]

    # ──────────────────────────────────────────────
    # Users & RBAC
    # ──────────────────────────────────────────────

    @classmethod
    def create_user(cls, user_id: str, email: str, name: str, password_hash: str, role: str = "user") -> dict:
        created_at = _utc_now_iso()
        with _sqlite_connection() as conn:
            conn.execute(
                """
                INSERT INTO users (id, email, name, password_hash, role, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, 1, ?);
                """,
                (user_id, email.lower(), name, password_hash, role, created_at),
            )
        return {
            "id": user_id,
            "email": email.lower(),
            "name": name,
            "role": role,
            "is_active": True,
            "created_at": created_at,
        }

    @classmethod
    def get_user_by_email(cls, email: str) -> dict | None:
        with _sqlite_connection() as conn:
            row = conn.execute(
                "SELECT id, email, name, password_hash, role, is_active, created_at FROM users WHERE email = ?;",
                (email.lower(),),
            ).fetchone()
            return dict(row) if row else None

    @classmethod
    def get_user_by_id(cls, user_id: str) -> dict | None:
        with _sqlite_connection() as conn:
            row = conn.execute(
                "SELECT id, email, name, role, is_active, created_at FROM users WHERE id = ?;",
                (user_id,),
            ).fetchone()
            return dict(row) if row else None

    @classmethod
    def update_user_admin(cls, user_id: str, role: str | None = None, is_active: bool | None = None) -> dict | None:
        with _sqlite_connection() as conn:
            if role is not None:
                conn.execute("UPDATE users SET role = ? WHERE id = ?;", (role, user_id))
            if is_active is not None:
                conn.execute("UPDATE users SET is_active = ? WHERE id = ?;", (1 if is_active else 0, user_id))
        return cls.get_user_by_id(user_id)

    @classmethod
    def get_users_cursor(cls, cursor: str | None = None, limit: int = 20) -> dict:
        limit = max(1, min(limit, 50))
        decoded = _decode_cursor(cursor)
        with _sqlite_connection() as conn:
            if decoded:
                c_at, c_id = decoded
                rows = conn.execute(
                    """
                    SELECT id, email, name, role, is_active, created_at
                    FROM users
                    WHERE (created_at < ? OR (created_at = ? AND id < ?))
                    ORDER BY created_at DESC, id DESC
                    LIMIT ?;
                    """,
                    (c_at, c_at, c_id, limit + 1),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, email, name, role, is_active, created_at
                    FROM users
                    ORDER BY created_at DESC, id DESC
                    LIMIT ?;
                    """,
                    (limit + 1,),
                ).fetchall()

        has_more = len(rows) > limit
        page_rows = [dict(r) for r in rows[:limit]]
        for r in page_rows:
            r["is_active"] = bool(r["is_active"])
        next_cursor = (
            _encode_cursor(page_rows[-1]["created_at"], page_rows[-1]["id"])
            if has_more and page_rows
            else None
        )
        return {"items": page_rows, "next_cursor": next_cursor, "has_more": has_more}

    # ──────────────────────────────────────────────
    # Analysis Jobs & Cursor Pagination
    # ──────────────────────────────────────────────

    @classmethod
    def create_analysis_job(cls, job_id: str, user_id: str, filename: str, status: str = "pending") -> None:
        with _sqlite_connection() as conn:
            conn.execute(
                """
                INSERT INTO analysis_jobs (id, user_id, filename, status, created_at)
                VALUES (?, ?, ?, ?, ?);
                """,
                (job_id, user_id, filename, status, _utc_now_iso()),
            )

    @classmethod
    def update_analysis_job(
        cls,
        job_id: str,
        status: str,
        plagiarism_score: float = 0.0,
        char_count: int = 0,
        sentence_count: int = 0,
        result_json: dict | None = None,
        error_message: str | None = None,
    ) -> None:
        with _sqlite_connection() as conn:
            conn.execute(
                """
                UPDATE analysis_jobs
                SET status = ?,
                    plagiarism_score = ?,
                    char_count = ?,
                    sentence_count = ?,
                    result_json = ?,
                    error_message = ?
                WHERE id = ?;
                """,
                (
                    status,
                    max(0.0, min(1.0, float(plagiarism_score))),
                    max(0, int(char_count)),
                    max(0, int(sentence_count)),
                    json.dumps(result_json) if result_json is not None else None,
                    error_message,
                    job_id,
                ),
            )

    @classmethod
    def get_analysis_job(cls, job_id: str) -> dict | None:
        with _sqlite_connection() as conn:
            row = conn.execute(
                """
                SELECT id, user_id, filename, status, plagiarism_score, char_count,
                       sentence_count, result_json, error_message, created_at
                FROM analysis_jobs
                WHERE id = ?;
                """,
                (job_id,),
            ).fetchone()
            if not row:
                return None
            item = dict(row)
            if item.get("result_json"):
                item["result"] = json.loads(item["result_json"])
            else:
                item["result"] = None
            item.pop("result_json", None)
            return item

    @classmethod
    def get_jobs_cursor(
        cls,
        user_id: str,
        is_admin: bool = False,
        cursor: str | None = None,
        limit: int = 10,
        search_query: str | None = None,
    ) -> dict:
        """Keyset cursor pagination backed by composite index (user_id, created_at DESC, id DESC)."""
        limit = max(1, min(limit, 50))
        decoded = _decode_cursor(cursor)

        conditions = []
        params: list = []

        if not is_admin:
            conditions.append("user_id = ?")
            params.append(user_id)

        if search_query:
            conditions.append("LOWER(filename) LIKE ?")
            params.append(f"%{search_query.lower()}%")

        if decoded:
            c_at, c_id = decoded
            conditions.append("(created_at < ? OR (created_at = ? AND id < ?))")
            params.extend([c_at, c_at, c_id])

        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        sql = f"""
            SELECT id, user_id, filename, status, plagiarism_score,
                   char_count, sentence_count, created_at
            FROM analysis_jobs
            {where_clause}
            ORDER BY created_at DESC, id DESC
            LIMIT ?;
        """
        params.append(limit + 1)

        with _sqlite_connection() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()

        has_more = len(rows) > limit
        items = [dict(r) for r in rows[:limit]]
        next_cursor = (
            _encode_cursor(items[-1]["created_at"], items[-1]["id"])
            if has_more and items
            else None
        )
        return {
            "items": items,
            "next_cursor": next_cursor,
            "has_more": has_more,
        }

    # ──────────────────────────────────────────────
    # Spend Cap & Audit Logging
    # ──────────────────────────────────────────────

    @classmethod
    def record_usage(cls, user_id: str, endpoint: str, units: int, estimated_cost_usd: float) -> None:
        with _sqlite_connection() as conn:
            conn.execute(
                """
                INSERT INTO usage_logs (user_id, endpoint, units, estimated_cost_usd, created_at)
                VALUES (?, ?, ?, ?, ?);
                """,
                (user_id, endpoint, units, estimated_cost_usd, _utc_now_iso()),
            )

    @classmethod
    def get_spend_summary(cls, user_id: str | None = None) -> dict:
        now = datetime.now(timezone.utc)
        day_prefix = now.strftime("%Y-%m-%d")
        month_prefix = now.strftime("%Y-%m")

        with _sqlite_connection() as conn:
            row_global_day = conn.execute(
                "SELECT COALESCE(SUM(estimated_cost_usd), 0.0) FROM usage_logs WHERE created_at LIKE ?;",
                (f"{day_prefix}%",),
            ).fetchone()
            row_global_month = conn.execute(
                "SELECT COALESCE(SUM(estimated_cost_usd), 0.0) FROM usage_logs WHERE created_at LIKE ?;",
                (f"{month_prefix}%",),
            ).fetchone()
            user_daily = 0.0
            user_requests_today = 0
            if user_id:
                row_user_day = conn.execute(
                    """
                    SELECT COALESCE(SUM(estimated_cost_usd), 0.0), COUNT(*)
                    FROM usage_logs
                    WHERE user_id = ? AND created_at LIKE ?;
                    """,
                    (user_id, f"{day_prefix}%"),
                ).fetchone()
                user_daily = float(row_user_day[0])
                user_requests_today = int(row_user_day[1])

        return {
            "global_daily_usd": round(float(row_global_day[0]), 6),
            "global_monthly_usd": round(float(row_global_month[0]), 6),
            "user_daily_usd": round(user_daily, 6),
            "user_requests_today": user_requests_today,
            "daily_cap_usd": settings.DAILY_SPEND_CAP_USD,
            "monthly_cap_usd": settings.MONTHLY_SPEND_CAP_USD,
            "user_daily_cap_usd": settings.USER_DAILY_SPEND_CAP_USD,
        }

    @classmethod
    def get_admin_spend_breakdown(cls) -> dict:
        now = datetime.now(timezone.utc)
        day_prefix = now.strftime("%Y-%m-%d")
        month_prefix = now.strftime("%Y-%m")
        with _sqlite_connection() as conn:
            by_endpoint = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT endpoint, COUNT(*) AS calls, COALESCE(SUM(estimated_cost_usd), 0.0) AS total_usd
                    FROM usage_logs
                    WHERE created_at LIKE ?
                    GROUP BY endpoint
                    ORDER BY total_usd DESC;
                    """,
                    (f"{month_prefix}%",),
                ).fetchall()
            ]
            top_users = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT u.email, u.role, COUNT(l.id) AS calls, COALESCE(SUM(l.estimated_cost_usd), 0.0) AS daily_usd
                    FROM usage_logs l
                    JOIN users u ON l.user_id = u.id
                    WHERE l.created_at LIKE ?
                    GROUP BY l.user_id
                    ORDER BY daily_usd DESC
                    LIMIT 10;
                    """,
                    (f"{day_prefix}%",),
                ).fetchall()
            ]
        summary = cls.get_spend_summary()
        summary["by_endpoint_month"] = by_endpoint
        summary["top_users_today"] = top_users
        return summary

    @classmethod
    def record_audit_log(
        cls,
        action: str,
        user_id: str | None = None,
        resource: str | None = None,
        ip_address: str | None = None,
        status_code: int | None = None,
    ) -> None:
        with _sqlite_connection() as conn:
            conn.execute(
                """
                INSERT INTO audit_logs (user_id, action, resource, ip_address, status_code, created_at)
                VALUES (?, ?, ?, ?, ?, ?);
                """,
                (user_id, action, resource, ip_address, status_code, _utc_now_iso()),
            )

    @classmethod
    def get_audit_logs_cursor(cls, cursor: str | None = None, limit: int = 20) -> dict:
        limit = max(1, min(limit, 50))
        decoded = _decode_cursor(cursor)
        with _sqlite_connection() as conn:
            if decoded:
                c_at, c_id = decoded
                rows = conn.execute(
                    """
                    SELECT id, user_id, action, resource, ip_address, status_code, created_at
                    FROM audit_logs
                    WHERE (created_at < ? OR (created_at = ? AND id < ?))
                    ORDER BY created_at DESC, id DESC
                    LIMIT ?;
                    """,
                    (c_at, c_at, int(c_id), limit + 1),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, user_id, action, resource, ip_address, status_code, created_at
                    FROM audit_logs
                    ORDER BY created_at DESC, id DESC
                    LIMIT ?;
                    """,
                    (limit + 1,),
                ).fetchall()

        has_more = len(rows) > limit
        items = [dict(r) for r in rows[:limit]]
        next_cursor = (
            _encode_cursor(items[-1]["created_at"], items[-1]["id"])
            if has_more and items
            else None
        )
        return {"items": items, "next_cursor": next_cursor, "has_more": has_more}

    @classmethod
    def get_db_rules_status(cls) -> dict:
        """Inspects active SQLite PRAGMA rules, constraints, and indexes."""
        with _sqlite_connection() as conn:
            fk = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
            jm = conn.execute("PRAGMA journal_mode;").fetchone()[0]
            indexes = [
                r["name"]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index' AND name LIKE 'idx_%' ORDER BY name;"
                ).fetchall()
            ]
            counts = {
                "documents": conn.execute("SELECT COUNT(*) FROM documents;").fetchone()[0],
                "sentences": conn.execute("SELECT COUNT(*) FROM sentences;").fetchone()[0],
                "users": conn.execute("SELECT COUNT(*) FROM users;").fetchone()[0],
                "analysis_jobs": conn.execute("SELECT COUNT(*) FROM analysis_jobs;").fetchone()[0],
                "usage_logs": conn.execute("SELECT COUNT(*) FROM usage_logs;").fetchone()[0],
                "audit_logs": conn.execute("SELECT COUNT(*) FROM audit_logs;").fetchone()[0],
            }
        return {
            "engine": "SQLite (WAL + FK Enforced)",
            "foreign_keys_enabled": bool(fk),
            "journal_mode": jm,
            "indexes": indexes,
            "row_counts": counts,
        }

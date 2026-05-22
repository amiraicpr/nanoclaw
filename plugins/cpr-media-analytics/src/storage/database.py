import sqlite3
import json
import re
from pathlib import Path
from datetime import datetime

from src.collectors.utils import TZ_TASHKENT

DB_PATH = Path(__file__).parent.parent.parent / "data" / "cpr_analytics.db"


def get_connection() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def init_db():
    conn = get_connection()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_type TEXT NOT NULL,
            source_name TEXT NOT NULL,
            external_id TEXT UNIQUE NOT NULL,
            title TEXT,
            content TEXT,
            url TEXT,
            category TEXT,
            image_url TEXT,
            published_at TEXT,
            collected_at TEXT NOT NULL,
            language TEXT,

            -- Сентимент
            sentiment_score REAL,
            sentiment_label TEXT,
            is_negative INTEGER DEFAULT 0,
            summary TEXT,
            topics TEXT,

            -- География
            city TEXT,
            is_tashkent_city INTEGER DEFAULT 0,
            is_tashkent_region INTEGER DEFAULT 0,
            district TEXT,

            -- Хокимият
            hokimiyat_related INTEGER DEFAULT 0,
            hokimiyat_level TEXT,

            -- Люди
            officials TEXT,
            author TEXT,

            -- Классификация
            issue_type TEXT,
            topic_tags TEXT,

            -- Комментарии
            comments_count INTEGER,
            comments_sentiment TEXT,

            -- Охват
            views_count INTEGER,
            shares_count INTEGER,

            -- Служебные
            is_reported INTEGER DEFAULT 0,
            analyzed_at TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_posts_source ON posts(source_name);
        CREATE INDEX IF NOT EXISTS idx_posts_published ON posts(published_at);
        CREATE INDEX IF NOT EXISTS idx_posts_sentiment ON posts(is_negative);
        CREATE INDEX IF NOT EXISTS idx_posts_reported ON posts(is_reported);

        CREATE TABLE IF NOT EXISTS comments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            post_id INTEGER NOT NULL,
            external_id TEXT UNIQUE,

            -- Основные поля
            author TEXT,
            content TEXT,
            published_at TEXT,
            collected_at TEXT NOT NULL,

            -- Источник
            source_name TEXT,
            source_url TEXT,
            post_url TEXT,

            -- Метрики
            likes INTEGER DEFAULT 0,
            dislikes INTEGER DEFAULT 0,
            replies_count INTEGER DEFAULT 0,
            is_reply INTEGER DEFAULT 0,
            reply_to_id INTEGER,

            -- Анализ (заполняется после)
            sentiment_score REAL,
            sentiment_label TEXT,
            summary TEXT,

            -- География
            city TEXT,
            district TEXT,

            -- Люди
            officials TEXT,

            -- Классификация
            issue_type TEXT,
            is_complaint INTEGER DEFAULT 0,
            is_question INTEGER DEFAULT 0,
            is_suggestion INTEGER DEFAULT 0,
            topic_tags TEXT,

            -- Служебные
            analyzed_at TEXT,

            FOREIGN KEY (post_id) REFERENCES posts(id)
        );

        CREATE INDEX IF NOT EXISTS idx_comments_post ON comments(post_id);

        CREATE TABLE IF NOT EXISTS reporter_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            post_id INTEGER NOT NULL,
            channel TEXT NOT NULL,
            sent_at TEXT NOT NULL,
            UNIQUE(post_id, channel)
        );
    """)
    conn.executescript("""
        -- Бот: история диалогов
        CREATE TABLE IF NOT EXISTS bot_conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            role TEXT NOT NULL,
            content_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            is_summary INTEGER DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_botconv_chat ON bot_conversations(chat_id, id);

        -- Бот: долгосрочная память (факты о пользователях)
        CREATE TABLE IF NOT EXISTS bot_memory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            fact TEXT NOT NULL,
            source TEXT DEFAULT 'auto',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_botmem_chat ON bot_memory(chat_id);
    """)

    # Миграция: добавляем новые колонки если их нет
    _migrate(conn)
    # Индексы на новые колонки (после миграции)
    for idx in [
        "CREATE INDEX IF NOT EXISTS idx_posts_hokimiyat ON posts(hokimiyat_related)",
        "CREATE INDEX IF NOT EXISTS idx_posts_city ON posts(city)",
        "CREATE INDEX IF NOT EXISTS idx_posts_district ON posts(district)",
        "CREATE INDEX IF NOT EXISTS idx_posts_issue ON posts(issue_type)",
        "CREATE INDEX IF NOT EXISTS idx_comments_author ON comments(author)",
        "CREATE INDEX IF NOT EXISTS idx_comments_sentiment ON comments(sentiment_label)",
        "CREATE INDEX IF NOT EXISTS idx_comments_complaint ON comments(is_complaint)",
    ]:
        conn.execute(idx)
    conn.commit()
    conn.close()


def _migrate(conn: sqlite3.Connection):
    """Добавляет новые колонки в существующую таблицу."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(posts)").fetchall()}
    new_columns = {
        "title_ru": "TEXT",
        "pr_action_required": "INTEGER DEFAULT 0",
        "pr_urgency": "TEXT",
        "pr_action_type": "TEXT",
        "pr_recommendation": "TEXT",
        "summary": "TEXT",
        "city": "TEXT",
        "is_tashkent_city": "INTEGER DEFAULT 0",
        "is_tashkent_region": "INTEGER DEFAULT 0",
        "district": "TEXT",
        "hokimiyat_related": "INTEGER DEFAULT 0",
        "hokimiyat_level": "TEXT",
        "officials": "TEXT",
        "author": "TEXT",
        "issue_type": "TEXT",
        "topic_tags": "TEXT",
        "comments_count": "INTEGER",
        "comments_sentiment": "TEXT",
        "views_count": "INTEGER",
        "shares_count": "INTEGER",
        "analyzed_at": "TEXT",
        "duplicate_of": "INTEGER",
    }
    for col, col_type in new_columns.items():
        if col not in existing:
            conn.execute(f"ALTER TABLE posts ADD COLUMN {col} {col_type}")

    # Миграция comments
    existing_c = {row[1] for row in conn.execute("PRAGMA table_info(comments)").fetchall()}
    comment_cols = {
        "source_name": "TEXT",
        "source_url": "TEXT",
        "post_url": "TEXT",
        "replies_count": "INTEGER DEFAULT 0",
        "is_reply": "INTEGER DEFAULT 0",
        "reply_to_id": "INTEGER",
        "summary": "TEXT",
        "city": "TEXT",
        "district": "TEXT",
        "officials": "TEXT",
        "issue_type": "TEXT",
        "is_complaint": "INTEGER DEFAULT 0",
        "is_question": "INTEGER DEFAULT 0",
        "is_suggestion": "INTEGER DEFAULT 0",
        "topic_tags": "TEXT",
        "analyzed_at": "TEXT",
    }
    for col, col_type in comment_cols.items():
        if col not in existing_c:
            conn.execute(f"ALTER TABLE comments ADD COLUMN {col} {col_type}")
    conn.commit()


def insert_post(post: dict) -> bool:
    """Вставляет пост с author/views, возвращает True если новый, False если дубликат."""
    conn = get_connection()
    try:
        conn.execute(
            """INSERT INTO posts
               (source_type, source_name, external_id, title, content, url,
                category, image_url, published_at, collected_at, language,
                author, views_count)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                post["source_type"],
                post["source_name"],
                post["external_id"],
                post.get("title"),
                post.get("content"),
                post.get("url"),
                post.get("category"),
                post.get("image_url"),
                post.get("published_at"),
                datetime.utcnow().isoformat(),
                post.get("language"),
                post.get("author"),
                post.get("views_count"),
            ),
        )
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        return False
    finally:
        conn.close()


def find_and_mark_duplicates():
    """Находит дубликаты по похожим заголовкам за тот же день."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT id, title, published_at, source_name FROM posts WHERE duplicate_of IS NULL AND title IS NOT NULL"
    ).fetchall()
    posts = [dict(r) for r in rows]

    stop_words = {"в", "и", "на", "по", "с", "за", "из", "о", "от", "к", "не", "что", "это",
                  "the", "a", "of", "va", "da", "bu", "bir", "bo'ldi", "uchun"}
    marked = 0
    seen: dict[tuple, int] = {}

    for p in sorted(posts, key=lambda x: x["id"]):
        title = p["title"]
        date = (p["published_at"] or "")[:10]
        if not date or not title:
            continue

        words = set(re.sub(r"[^\w\s]", "", title.lower()).split()) - stop_words
        if len(words) < 3:
            continue

        for (d, seen_words), first_id in seen.items():
            if d != date or first_id == p["id"]:
                continue
            overlap = words & seen_words
            union = words | seen_words
            if union and len(overlap) / len(union) > 0.5:
                conn.execute("UPDATE posts SET duplicate_of = ? WHERE id = ?", (first_id, p["id"]))
                marked += 1
                break
        else:
            seen[(date, frozenset(words))] = p["id"]

    conn.commit()
    conn.close()
    return marked


def update_analysis(post_id: int, analysis: dict):
    """Обновляет пост полными результатами анализа."""
    conn = get_connection()
    title_ru = analysis.get("title_ru")
    if title_ru and isinstance(title_ru, str):
        title_ru = title_ru.strip() or None
    else:
        title_ru = None

    pr_rec = analysis.get("pr_recommendation")
    if isinstance(pr_rec, (dict, list)):
        pr_rec_str = json.dumps(pr_rec, ensure_ascii=False)
    elif isinstance(pr_rec, str) and pr_rec.strip():
        pr_rec_str = pr_rec
    else:
        pr_rec_str = None

    pr_urgency = analysis.get("pr_urgency")
    if pr_urgency not in ("low", "medium", "high", "critical"):
        pr_urgency = None

    pr_action_type = analysis.get("pr_action_type")
    if pr_action_type not in (
        "comment_reply", "official_post", "press_release", "monitor", "no_action"
    ):
        pr_action_type = None

    # Some string fields the model occasionally returns as lists (e.g.
    # district: ["Чиланзар", "Сергели"]). SQLite can't bind a list. Coerce
    # to a comma-joined string, drop empties, fall back to None.
    def _flatten_str(value):
        if value is None:
            return None
        if isinstance(value, list):
            joined = ", ".join(str(v).strip() for v in value if v)
            return joined or None
        s = str(value).strip()
        return s or None

    city = _flatten_str(analysis.get("city"))
    district = _flatten_str(analysis.get("district"))
    hokimiyat_level = _flatten_str(analysis.get("hokimiyat_level"))
    author = _flatten_str(analysis.get("author"))
    issue_type = _flatten_str(analysis.get("issue_type"))
    summary = _flatten_str(analysis.get("summary"))

    conn.execute(
        """UPDATE posts SET
            sentiment_score = ?,
            sentiment_label = ?,
            is_negative = ?,
            title_ru = ?,
            summary = ?,
            topics = ?,
            city = ?,
            is_tashkent_city = ?,
            is_tashkent_region = ?,
            district = ?,
            hokimiyat_related = ?,
            hokimiyat_level = ?,
            officials = ?,
            author = ?,
            issue_type = ?,
            topic_tags = ?,
            pr_action_required = ?,
            pr_urgency = ?,
            pr_action_type = ?,
            pr_recommendation = ?,
            analyzed_at = ?
        WHERE id = ?""",
        (
            analysis.get("score", 0),
            analysis.get("label", "neutral"),
            # int(bool(...)) defends against None — Haiku sometimes returns
            # null for bool fields it couldn't infer, and int(None) raises
            # TypeError. None → False → 0 is the right semantic anyway.
            int(bool(analysis.get("is_negative"))),
            title_ru,
            summary,
            json.dumps(analysis.get("topics", []), ensure_ascii=False),
            city,
            int(bool(analysis.get("is_tashkent_city"))),
            int(bool(analysis.get("is_tashkent_region"))),
            district,
            int(bool(analysis.get("hokimiyat_related"))),
            hokimiyat_level,
            json.dumps(analysis.get("officials", []), ensure_ascii=False),
            author,
            issue_type,
            json.dumps(analysis.get("topic_tags", []), ensure_ascii=False),
            int(bool(analysis.get("pr_action_required"))),
            pr_urgency,
            pr_action_type,
            pr_rec_str,
            datetime.utcnow().isoformat(),
            post_id,
        ),
    )
    conn.commit()
    conn.close()


def update_comments_stats(post_id: int, count: int, sentiment: str):
    conn = get_connection()
    conn.execute(
        "UPDATE posts SET comments_count = ?, comments_sentiment = ? WHERE id = ?",
        (count, sentiment, post_id),
    )
    conn.commit()
    conn.close()


def insert_comment(comment: dict) -> bool:
    """Вставляет комментарий с полными метаданными."""
    conn = get_connection()
    try:
        conn.execute(
            """INSERT INTO comments
               (post_id, external_id, author, content, published_at, collected_at,
                source_name, source_url, post_url, likes, dislikes,
                is_reply, reply_to_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                comment["post_id"],
                comment.get("external_id"),
                comment.get("author"),
                comment.get("content"),
                comment.get("published_at"),
                datetime.utcnow().isoformat(),
                comment.get("source_name"),
                comment.get("source_url"),
                comment.get("post_url"),
                comment.get("likes", 0),
                comment.get("dislikes", 0),
                int(comment.get("is_reply", False)),
                comment.get("reply_to_id"),
            ),
        )
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        return False
    finally:
        conn.close()


def update_comment_analysis(comment_id: int, analysis: dict):
    """Обновляет комментарий результатами анализа."""
    conn = get_connection()
    conn.execute(
        """UPDATE comments SET
            sentiment_score = ?,
            sentiment_label = ?,
            summary = ?,
            city = ?,
            district = ?,
            officials = ?,
            issue_type = ?,
            is_complaint = ?,
            is_question = ?,
            is_suggestion = ?,
            topic_tags = ?,
            analyzed_at = ?
        WHERE id = ?""",
        (
            analysis.get("score", 0),
            analysis.get("label", "neutral"),
            analysis.get("summary"),
            analysis.get("city"),
            analysis.get("district"),
            json.dumps(analysis.get("officials", []), ensure_ascii=False),
            analysis.get("issue_type"),
            int(analysis.get("is_complaint", False)),
            int(analysis.get("is_question", False)),
            int(analysis.get("is_suggestion", False)),
            json.dumps(analysis.get("topic_tags", []), ensure_ascii=False),
            datetime.utcnow().isoformat(),
            comment_id,
        ),
    )
    conn.commit()
    conn.close()


def get_unanalyzed_comments() -> list[dict]:
    """Комментарии без анализа."""
    conn = get_connection()
    rows = conn.execute(
        """SELECT c.*, p.title as post_title, p.source_name as post_source
           FROM comments c
           JOIN posts p ON c.post_id = p.id
           WHERE c.analyzed_at IS NULL
           ORDER BY c.post_id"""
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_comments_for_post(post_id: int) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM comments WHERE post_id = ? ORDER BY published_at", (post_id,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_posts_without_comments_check() -> list[dict]:
    """Посты с сайтов, поддерживающих комментарии, без проверки."""
    conn = get_connection()
    rows = conn.execute(
        """SELECT * FROM posts
           WHERE source_name IN ('gazeta.uz')
             AND comments_count IS NULL
           ORDER BY published_at DESC"""
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_top_commenters(limit: int = 20) -> list[dict]:
    """Топ авторов комментариев."""
    conn = get_connection()
    rows = conn.execute(
        """SELECT
             author,
             COUNT(*) as total,
             SUM(CASE WHEN sentiment_label = 'negative' THEN 1 ELSE 0 END) as negative,
             SUM(CASE WHEN sentiment_label = 'positive' THEN 1 ELSE 0 END) as positive,
             SUM(CASE WHEN is_complaint THEN 1 ELSE 0 END) as complaints,
             SUM(likes) as total_likes,
             SUM(dislikes) as total_dislikes,
             GROUP_CONCAT(DISTINCT source_name) as sources
           FROM comments
           WHERE author IS NOT NULL AND author != ''
           GROUP BY author
           ORDER BY total DESC
           LIMIT ?""",
        (limit,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_comments_stats() -> dict:
    """Статистика по комментариям."""
    conn = get_connection()
    row = conn.execute(
        """SELECT
             COUNT(*) as total,
             COUNT(DISTINCT author) as unique_authors,
             SUM(CASE WHEN sentiment_label = 'negative' THEN 1 ELSE 0 END) as negative,
             SUM(CASE WHEN sentiment_label = 'positive' THEN 1 ELSE 0 END) as positive,
             SUM(CASE WHEN is_complaint THEN 1 ELSE 0 END) as complaints,
             SUM(CASE WHEN is_question THEN 1 ELSE 0 END) as questions,
             SUM(CASE WHEN is_suggestion THEN 1 ELSE 0 END) as suggestions,
             COUNT(DISTINCT post_id) as posts_with_comments,
             SUM(CASE WHEN analyzed_at IS NOT NULL THEN 1 ELSE 0 END) as analyzed
           FROM comments"""
    ).fetchone()
    conn.close()
    return dict(row) if row else {}


# Старая функция для обратной совместимости
def update_sentiment(post_id: int, score: float, label: str, is_negative: bool):
    conn = get_connection()
    conn.execute(
        """UPDATE posts
           SET sentiment_score = ?, sentiment_label = ?, is_negative = ?
           WHERE id = ?""",
        (score, label, int(is_negative), post_id),
    )
    conn.commit()
    conn.close()


def get_unreported_posts() -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM posts WHERE is_reported = 0 ORDER BY published_at DESC"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_unanalyzed_posts() -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM posts WHERE analyzed_at IS NULL ORDER BY published_at DESC"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_hokimiyat_posts(only_new: bool = False) -> list[dict]:
    conn = get_connection()
    q = "SELECT * FROM posts WHERE hokimiyat_related = 1"
    if only_new:
        q += " AND is_reported = 0"
    q += " ORDER BY published_at DESC"
    rows = conn.execute(q).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def mark_reported(post_ids: list[int]):
    if not post_ids:
        return
    conn = get_connection()
    placeholders = ",".join("?" for _ in post_ids)
    conn.execute(
        f"UPDATE posts SET is_reported = 1 WHERE id IN ({placeholders})", post_ids
    )
    conn.commit()
    conn.close()


def get_unreported_for_channel(channel: str) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        """SELECT p.* FROM posts p
           WHERE p.analyzed_at IS NOT NULL
             AND p.id NOT IN (
                 SELECT post_id FROM reporter_log WHERE channel = ?
             )
           ORDER BY p.published_at DESC""",
        (channel,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def mark_reported_to_channel(post_ids: list[int], channel: str):
    if not post_ids:
        return
    conn = get_connection()
    now = datetime.utcnow().isoformat()
    for pid in post_ids:
        try:
            conn.execute(
                "INSERT INTO reporter_log (post_id, channel, sent_at) VALUES (?, ?, ?)",
                (pid, channel, now),
            )
        except sqlite3.IntegrityError:
            pass
    conn.commit()
    conn.close()


def get_daily_stats(date: str | None = None) -> dict:
    """Статистика за день. Фильтрует по published_at (с fallback на collected_at).

    Раньше фильтровал по collected_at — это пускало в дайджест старые статьи,
    которые скрейпер случайно подобрал с главной страницы (например мартовскую
    публикацию в апрельский отчёт), а также telegram-бэкфилл.
    """
    if date is None:
        date = datetime.now(TZ_TASHKENT).strftime("%Y-%m-%d")
    conn = get_connection()
    row = conn.execute(
        """SELECT
             COUNT(*) as total,
             SUM(CASE WHEN is_negative THEN 1 ELSE 0 END) as negative,
             SUM(CASE WHEN hokimiyat_related THEN 1 ELSE 0 END) as hokimiyat,
             COUNT(DISTINCT source_name) as sources,
             COUNT(DISTINCT city) as cities
           FROM posts
           WHERE substr(COALESCE(published_at, collected_at), 1, 10) = ?""",
        (date,),
    ).fetchone()
    conn.close()
    return dict(row) if row else {"total": 0, "negative": 0, "hokimiyat": 0, "sources": 0, "cities": 0}


# ── Bot memory persistence ───────────────────────────────────────

def save_bot_message(chat_id: int, role: str, content_json: str, is_summary: bool = False):
    conn = get_connection()
    conn.execute(
        "INSERT INTO bot_conversations (chat_id, role, content_json, created_at, is_summary) VALUES (?, ?, ?, ?, ?)",
        (chat_id, role, content_json, datetime.utcnow().isoformat(), int(is_summary)),
    )
    conn.commit()
    conn.close()


def load_bot_conversation(chat_id: int) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT id, role, content_json, is_summary FROM bot_conversations WHERE chat_id = ? ORDER BY id",
        (chat_id,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def count_bot_messages(chat_id: int) -> int:
    conn = get_connection()
    row = conn.execute(
        "SELECT COUNT(*) FROM bot_conversations WHERE chat_id = ? AND is_summary = 0",
        (chat_id,),
    ).fetchone()
    conn.close()
    return row[0] if row else 0


def delete_old_bot_messages(chat_id: int, keep_last: int = 10):
    """Удаляет старые сообщения, оставляя последние keep_last + summary."""
    conn = get_connection()
    ids_to_keep = conn.execute(
        "SELECT id FROM bot_conversations WHERE chat_id = ? AND is_summary = 0 ORDER BY id DESC LIMIT ?",
        (chat_id, keep_last),
    ).fetchall()
    keep_ids = {r[0] for r in ids_to_keep}
    if keep_ids:
        placeholders = ",".join("?" * len(keep_ids))
        conn.execute(
            f"DELETE FROM bot_conversations WHERE chat_id = ? AND is_summary = 0 AND id NOT IN ({placeholders})",
            [chat_id] + list(keep_ids),
        )
    # Удаляем старые summary (оставляем только последний)
    conn.execute(
        """DELETE FROM bot_conversations WHERE chat_id = ? AND is_summary = 1
           AND id NOT IN (SELECT id FROM bot_conversations WHERE chat_id = ? AND is_summary = 1 ORDER BY id DESC LIMIT 1)""",
        (chat_id, chat_id),
    )
    conn.commit()
    conn.close()


def clear_bot_conversation(chat_id: int):
    conn = get_connection()
    conn.execute("DELETE FROM bot_conversations WHERE chat_id = ?", (chat_id,))
    conn.commit()
    conn.close()


def save_bot_memory(chat_id: int, fact: str, source: str = "auto"):
    conn = get_connection()
    # Дедупликация: не вставляем если точно такой факт уже есть
    existing = conn.execute(
        "SELECT id FROM bot_memory WHERE chat_id = ? AND fact = ?",
        (chat_id, fact),
    ).fetchone()
    if not existing:
        conn.execute(
            "INSERT INTO bot_memory (chat_id, fact, source, created_at) VALUES (?, ?, ?, ?)",
            (chat_id, fact, source, datetime.utcnow().isoformat()),
        )
        conn.commit()
    conn.close()


def load_bot_memory(chat_id: int) -> list[str]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT fact FROM bot_memory WHERE chat_id = ? ORDER BY id",
        (chat_id,),
    ).fetchall()
    conn.close()
    return [r[0] for r in rows]


def delete_bot_memory(chat_id: int, fact_fragment: str) -> int:
    """Удаляет факты содержащие fragment. Возвращает кол-во удалённых."""
    conn = get_connection()
    cursor = conn.execute(
        "DELETE FROM bot_memory WHERE chat_id = ? AND LOWER(fact) LIKE ?",
        (chat_id, f"%{fact_fragment.lower()}%"),
    )
    conn.commit()
    deleted = cursor.rowcount
    conn.close()
    return deleted

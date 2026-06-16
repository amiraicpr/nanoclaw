"""Хранилище радара внешнего финансирования: SQLite (cpr_finance.db).

Повторяет паттерны media-analytics:
- WAL + busy_timeout, row_factory=Row;
- insert_*(d) возвращает False при дубликате (IntegrityError по external_id);
- AI-поля заполняются отдельным шагом categorize.py (temperature=0),
  массивы хранятся как JSON-строки (json.dumps).

Контракт коллектора: каждый источник вставляет dict с ключами
source_type, source_name, external_id (UNIQUE-дедуп), title, content, url,
published_at, language. AI-поля и evidence_snippet добавляются позже.
"""
import os
import json
import re
import sqlite3
from pathlib import Path
from datetime import datetime

# Путь к БД. Можно переопределить через FINANCE_DB (для тестов / отдельных прогонов).
DB_PATH = Path(
    os.environ.get(
        "FINANCE_DB",
        str(Path(__file__).parent.parent.parent / "data" / "cpr_finance.db"),
    )
)


# ── Lender canonicalization ──────────────────────────────────────
#
# Одну и ту же организацию модель (и разные источники) могут назвать
# по-разному: "EXIM" / "US EXIM", "AIIB" / "AIIB (Asian Infrastructure
# Investment Bank)" / "Asian Infrastructure Investment Bank". Это плодит
# дубли-кредиторов в группировках. canonicalize_lender() сводит известные
# варианты к короткому каноническому имени. Сопоставление регистронезависимое
# по подстрокам/алиасам. Если ни один алиас не совпал — значение возвращается
# КАК ЕСТЬ (канон не навязываем). Пустое/blank-значение тоже не трогаем —
# не выдумываем кредитора.
#
# Порядок важен: более специфичные алиасы идут раньше общих токенов
# (например, "asian infrastructure investment bank" до "asian development
# bank" не пересекаются, но "us exim"/"us dfc" должны опережать общие).
# Применяется как ЕДИНАЯ точка нормализации внутри update_deal_analysis(),
# поэтому срабатывает всегда, независимо от вывода модели.
_LENDER_CANONICAL: list[tuple[str, tuple[str, ...]]] = [
    ("EBRD", ("ebrd", "european bank for reconstruction")),
    ("IFC", ("ifc", "international finance corporation")),
    ("AIIB", ("aiib", "asian infrastructure investment bank")),
    ("ADB", ("adb", "asian development bank")),
    ("JICA", ("jica", "japan international cooperation")),
    ("World Bank", ("world bank", "the world bank", "ibrd",
                    "international bank for reconstruction",
                    "international development association")),
    ("US EXIM", ("us exim", "u.s. exim", "exim",
                 "export-import bank", "export import bank")),
    ("US DFC", ("us dfc", "u.s. dfc", "dfc",
                "development finance corporation", "opic")),
    ("IsDB", ("isdb", "islamic development bank")),
    ("KfW", ("kfw", "kreditanstalt für wiederaufbau",
             "kreditanstalt fur wiederaufbau")),
    ("OECD", ("oecd",)),
]


def canonicalize_lender(value):
    """Сопоставляет вариант названия института с коротким каноническим
    именем (EBRD, IFC, ADB, AIIB, JICA, World Bank, US EXIM, US DFC, IsDB,
    KfW, OECD). Регистронезависимо по подстрокам/алиасам. Если совпадения
    нет — возвращает исходное значение без изменений (канон не навязываем).
    Пустое/blank-значение возвращается как есть (кредитора не выдумываем)."""
    if not isinstance(value, str) or not value.strip():
        return value
    low = value.lower()
    for canonical, aliases in _LENDER_CANONICAL:
        for alias in aliases:
            if alias in low:
                return canonical
    return value


def get_connection() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    # journal_mode=DELETE (НЕ WAL): БД монтируется read-only в контейнер
    # amir-finance и читается кросс-маунт. WAL требует -shm/-wal, что ломает
    # RO-чтение через bind-mount — nanoclaw по той же причине держит session-DB
    # на DELETE. Поток записи низкий (коллектор раз в ~6ч), busy_timeout хватает.
    conn.execute("PRAGMA journal_mode=DELETE")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def init_db():
    conn = get_connection()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS deals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_type TEXT NOT NULL,
            source_name TEXT NOT NULL,
            external_id TEXT UNIQUE NOT NULL,
            title TEXT,
            content TEXT,
            url TEXT,
            published_at TEXT,
            collected_at TEXT NOT NULL,
            language TEXT,
            -- AI-categorization fields (filled by categorize.py, temperature=0):
            is_finance_deal INTEGER DEFAULT 0,
            deal_type TEXT,                 -- loan|credit_line|syndication|eurobond|guarantee|grant|equity|framework
            lender TEXT,
            borrower TEXT,
            intermediary_bank TEXT,
            amount_value REAL,              -- only if explicit in text, else NULL
            amount_currency TEXT,           -- only if explicit, else NULL
            sector_tags TEXT,               -- JSON array
            channel TEXT,                   -- e.g. "credit line via local bank" | "direct" | "ECA-backed"
            availability_for_business TEXT, -- what this opens for UZ business, from text only
            summary_ru TEXT,
            confidence TEXT,                -- 'A' (official disclosure) | 'B' (business media) | 'C' (Telegram)
            evidence_snippet TEXT,          -- verbatim quote supporting the extraction (MANDATORY)
            is_domestic INTEGER DEFAULT 0,  -- 0 for external financing; reserved for Part 2 (internal)
            analyzed_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_deals_lender ON deals(lender);
        CREATE INDEX IF NOT EXISTS idx_deals_type ON deals(deal_type);
        CREATE INDEX IF NOT EXISTS idx_deals_published ON deals(published_at);
        CREATE INDEX IF NOT EXISTS idx_deals_confidence ON deals(confidence);
        CREATE INDEX IF NOT EXISTS idx_deals_analyzed ON deals(analyzed_at);

        CREATE TABLE IF NOT EXISTS regulatory_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_type TEXT NOT NULL,
            source_name TEXT NOT NULL,
            external_id TEXT UNIQUE NOT NULL,
            event_type TEXT,                -- jackson_vanik|oecd_category|sanctions|eca|other
            title TEXT,
            content TEXT,
            summary_ru TEXT,
            status TEXT,                    -- current status string, from text only
            status_date TEXT,
            url TEXT,
            confidence TEXT,                -- 'A'|'B'|'C'
            evidence_snippet TEXT,          -- MANDATORY verbatim quote
            published_at TEXT,
            collected_at TEXT NOT NULL,
            analyzed_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_reg_type ON regulatory_events(event_type);
        CREATE INDEX IF NOT EXISTS idx_reg_date ON regulatory_events(status_date);

        CREATE TABLE IF NOT EXISTS institutions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            inst_type TEXT,                 -- mdb|dfi|eca|commercial|other
            country TEXT,
            profile_ru TEXT,
            typical_instruments TEXT,       -- JSON array
            uz_portfolio_note TEXT,
            updated_at TEXT
        );

        CREATE TABLE IF NOT EXISTS sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            url TEXT,
            source_type TEXT,
            cadence TEXT,
            last_ok_at TEXT,
            last_status TEXT
        );

        -- ВОЗМОЖНОСТИ финансирования для предпринимателей/дехкан УЗ — то, подо
        -- что КЛИЕНТ может подать заявку (в отличие от deals — уже совершённых
        -- сделок). Ядро консалтингового продукта. Поля collateral/feasibility —
        -- ключевые: ставятся 'no'/'partial' ТОЛЬКО при дословной цитате (иначе
        -- 'unknown'); ложное «без залога» опаснее пропуска.
        CREATE TABLE IF NOT EXISTS programs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            external_id TEXT UNIQUE NOT NULL,    -- hash(provider+apply_via+title)
            title TEXT NOT NULL,
            provider TEXT,                       -- источник средств: EBRD/IFC/IFAD/Госфонд/банк
            apply_via TEXT,                      -- ГДЕ подать: Hamkorbank/Agrobank/…
            apply_channel_type TEXT,             -- bank|dfi_direct|gov_fund|leasing|mfo
            target_segment TEXT,                 -- JSON: ["agri","dehkan","women","msme",…]
            instrument TEXT,                     -- loan|credit_line|guarantee|grant|leasing|micro|eca_buyer_credit
            collateral_required TEXT,            -- yes|no|partial|guarantee_substitutes|unknown
            collateral_note TEXT,
            feasibility_study_required TEXT,     -- yes|no|simplified|unknown
            amount_min REAL, amount_max REAL, amount_currency TEXT,
            rate_note TEXT,
            tenor_note TEXT,
            eligibility TEXT,
            how_to_apply TEXT,
            linked_deal_ids TEXT,                -- JSON: связь с deals (банк-проводник)
            summary_ru TEXT,
            source_url TEXT,
            confidence TEXT,                     -- A=страница банка/декрет, B=пресс-релиз, C=вторичка
            evidence_snippet TEXT,
            status TEXT DEFAULT 'unverified',    -- active|expired|unverified
            collected_at TEXT, analyzed_at TEXT, last_verified_at TEXT
        );
    """)
    conn.commit()
    conn.close()


# ── Deals ────────────────────────────────────────────────────────

def insert_deal(d: dict) -> bool:
    """Вставляет сырую собранную сделку, возвращает True если новая, False если дубликат.

    Дедуп по external_id (UNIQUE). AI-поля и evidence_snippet тут НЕ пишутся —
    их заполняет categorize.py через update_deal_analysis(). ИСКЛЮЧЕНИЕ:
    amount_value/amount_currency, если коллектор задал их детерминированно из
    структурного поля источника, пишутся уже здесь — и update_deal_analysis их
    не перетирает (см. COALESCE там).
    """
    conn = get_connection()
    try:
        conn.execute(
            """INSERT INTO deals
               (source_type, source_name, external_id, title, content, url,
                published_at, collected_at, language,
                amount_value, amount_currency)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                d["source_type"],
                d["source_name"],
                d["external_id"],
                d.get("title"),
                d.get("content"),
                d.get("url"),
                d.get("published_at"),
                d.get("collected_at") or datetime.utcnow().isoformat(),
                d.get("language"),
                d.get("amount_value"),
                d.get("amount_currency"),
            ),
        )
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        return False
    finally:
        conn.close()


def get_unanalyzed_deals(limit: int = 100) -> list[dict]:
    """Сделки без AI-категоризации (analyzed_at IS NULL), старейшие первыми."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM deals WHERE analyzed_at IS NULL ORDER BY id LIMIT ?",
        (limit,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def update_deal_analysis(deal_id: int, fields: dict):
    """Обновляет AI-поля сделки. sector_tags сериализуется в JSON.

    confidence — тир источника ('A' раскрытие института | 'B' деловое СМИ | 'C' TG).
    evidence_snippet — обязательная дословная цитата из текста.
    """
    sector_tags = fields.get("sector_tags")
    if isinstance(sector_tags, (list, dict)):
        sector_tags = json.dumps(sector_tags, ensure_ascii=False)
    elif isinstance(sector_tags, str) and sector_tags.strip():
        sector_tags = sector_tags
    else:
        sector_tags = None

    # Единая точка нормализации кредитора/банка-посредника: канонизируем ДО
    # записи, чтобы поле ВСЕГДА было нормализовано независимо от вывода модели.
    # Пустые/blank-значения canonicalize_lender() оставляет как есть.
    lender = canonicalize_lender(fields.get("lender"))
    intermediary_bank = canonicalize_lender(fields.get("intermediary_bank"))

    conn = get_connection()
    conn.execute(
        """UPDATE deals SET
            is_finance_deal = ?,
            deal_type = ?,
            lender = ?,
            borrower = ?,
            intermediary_bank = ?,
            amount_value = COALESCE(amount_value, ?),
            amount_currency = COALESCE(amount_currency, ?),
            sector_tags = ?,
            channel = ?,
            availability_for_business = ?,
            summary_ru = ?,
            confidence = ?,
            evidence_snippet = ?,
            analyzed_at = ?
        WHERE id = ?""",
        (
            int(bool(fields.get("is_finance_deal"))),
            fields.get("deal_type"),
            lender,
            fields.get("borrower"),
            intermediary_bank,
            fields.get("amount_value"),
            fields.get("amount_currency"),
            sector_tags,
            fields.get("channel"),
            fields.get("availability_for_business"),
            fields.get("summary_ru"),
            fields.get("confidence"),
            fields.get("evidence_snippet"),
            datetime.utcnow().isoformat(),
            deal_id,
        ),
    )
    conn.commit()
    conn.close()


def normalize_existing_lenders() -> dict:
    """Одноразовый бэкфилл: применяет canonicalize_lender() к УЖЕ записанным
    строкам deals (поля lender и intermediary_bank). Чинит исторические дубли
    («EXIM» vs «US EXIM», три варианта AIIB и т.п.), оставшиеся до того, как
    нормализация переехала в update_deal_analysis(). Пустые/blank-значения не
    трогает (canonicalize_lender возвращает их как есть). Идемпотентно.

    Возвращает {"lender": <кол-во изменённых>, "intermediary_bank": <...>}."""
    conn = get_connection()
    changed = {"lender": 0, "intermediary_bank": 0}
    for col in ("lender", "intermediary_bank"):
        rows = conn.execute(
            f"SELECT id, {col} AS val FROM deals WHERE {col} IS NOT NULL"
        ).fetchall()
        for r in rows:
            canon = canonicalize_lender(r["val"])
            if canon != r["val"]:
                conn.execute(
                    f"UPDATE deals SET {col} = ? WHERE id = ?", (canon, r["id"])
                )
                changed[col] += 1
    conn.commit()
    conn.close()
    return changed


_WB_MILLIONS_RE = re.compile(r"Total commitment:\s*([\d.,]+)\s*\(USD millions\)", re.I)
_WB_ABS_RE = re.compile(r"Total commitment:\s*USD\s*([\d.,]+)", re.I)


def normalize_existing_amounts() -> dict:
    """Одноразовый бэкфилл сумм по verbatim-контенту World Bank.

    Историческая ошибка: curr_total_commitment у WB — в МЛН USD, но клался в
    текст как «N (USD millions)», и AI извлекал N как абсолютную сумму ($950
    вместо $950M). Пере-выводим сумму детерминированно из content в АБСОЛЮТНЫХ
    USD. Совпадает с новым форматом коллектора (там тоже абсолютное), поэтому
    идемпотентно. Затрагивает только строки с «Total commitment:» (формат WB).

    Возвращает {"fixed": <изменено>, "scanned": <WB-строк с суммой>}."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT id, content, amount_value FROM deals WHERE content LIKE '%Total commitment:%'"
    ).fetchall()
    fixed = 0
    for r in rows:
        content = r["content"] or ""
        m = _WB_MILLIONS_RE.search(content)
        try:
            if m:
                val = float(m.group(1).replace(",", "")) * 1_000_000
            else:
                m2 = _WB_ABS_RE.search(content)
                if not m2:
                    continue
                val = float(m2.group(1).replace(",", ""))
        except ValueError:
            continue
        if r["amount_value"] != val:
            conn.execute(
                "UPDATE deals SET amount_value = ?, amount_currency = 'USD' WHERE id = ?",
                (val, r["id"]),
            )
            fixed += 1
    conn.commit()
    n = len(rows)
    conn.close()
    return {"fixed": fixed, "scanned": n}


_MAGNITUDE = {"billion": 1e9, "млрд": 1e9, "million": 1e6, "млн": 1e6, "mln": 1e6}


def fix_amount_units(value, content: str | None):
    """Чинит потерю множителя: AI извлекает «USD670 million» как 670, отбрасывая
    единицу. Если число «голое» (< 1e6) И в тексте РОВНО оно стоит перед
    million/billion/млн/млрд — домножаем. Срабатывает только при дословном
    совпадении числа со множителем в источнике (не трогает легитимные мелкие
    суммы вроде 550 000, записанные абсолютно). Возвращает исправленное число."""
    if value is None or not content:
        return value
    try:
        v = float(value)
    except (TypeError, ValueError):
        return value
    if v >= 1_000_000 or v <= 0:
        return value
    text = content.lower()
    cands = {f"{v:g}"}
    if v == int(v):
        cands.add(str(int(v)))
    for ns in cands:
        m = re.search(r"(?<![\d.])" + re.escape(ns) + r"\s*(billion|млрд|million|млн|mln)", text)
        if m:
            return v * _MAGNITUDE[m.group(1)]
    return value


def backfill_amount_units() -> dict:
    """Бэкфилл C1/C2: применяет fix_amount_units ко ВСЕМ сделкам с подозрительно
    малой суммой (< 1e6). Прямой UPDATE — обходит заморозку COALESCE в
    update_deal_analysis. Идемпотентно (исправленные уже >= 1e6 не трогаются)."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT id, amount_value, content FROM deals "
        "WHERE is_finance_deal=1 AND amount_value IS NOT NULL AND amount_value < 1000000"
    ).fetchall()
    fixed = 0
    for r in rows:
        new = fix_amount_units(r["amount_value"], r["content"])
        if new is not None and new != r["amount_value"]:
            conn.execute("UPDATE deals SET amount_value = ? WHERE id = ?", (new, r["id"]))
            fixed += 1
    conn.commit()
    n = len(rows)
    conn.close()
    return {"fixed": fixed, "scanned": n}


def get_deals_missing_amount(lender: str, limit: int = 100) -> list[dict]:
    """Сделки данного кредитора без суммы, но с detail-URL — кандидаты на
    обогащение с detail-страницы. Новейшие первыми."""
    conn = get_connection()
    rows = conn.execute(
        """SELECT id, url FROM deals
           WHERE lender = ? AND amount_value IS NULL AND url LIKE 'http%'
           ORDER BY COALESCE(analyzed_at, collected_at) DESC
           LIMIT ?""",
        (lender, limit),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def set_deal_amount(deal_id: int, amount_value: float, amount_currency: str) -> None:
    """Точечно проставляет сумму (детерминированно извлечённую с detail-страницы)."""
    conn = get_connection()
    conn.execute(
        "UPDATE deals SET amount_value = ?, amount_currency = ? WHERE id = ?",
        (amount_value, amount_currency, deal_id),
    )
    conn.commit()
    conn.close()


# ── Regulatory events ────────────────────────────────────────────

def insert_regulatory(d: dict) -> bool:
    """Вставляет сырое регуляторное событие, дедуп по external_id.

    Таблица regulatory_events не хранит language (его нет в схеме) — ключ
    из контракта коллектора молча игнорируется.
    """
    conn = get_connection()
    try:
        conn.execute(
            """INSERT INTO regulatory_events
               (source_type, source_name, external_id, title, content, url,
                published_at, collected_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                d["source_type"],
                d["source_name"],
                d["external_id"],
                d.get("title"),
                d.get("content"),
                d.get("url"),
                d.get("published_at"),
                d.get("collected_at") or datetime.utcnow().isoformat(),
            ),
        )
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        return False
    finally:
        conn.close()


def get_unanalyzed_regulatory(limit: int = 100) -> list[dict]:
    """Регуляторные события без AI-анализа (analyzed_at IS NULL)."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM regulatory_events WHERE analyzed_at IS NULL ORDER BY id LIMIT ?",
        (limit,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def update_regulatory_analysis(reg_id: int, fields: dict):
    """Обновляет AI-поля регуляторного события.

    Статус-трекинг (Джексон-Вэник и пр.) — только из текста, с обязательной
    цитатой evidence_snippet; «утверждение ≠ факт».
    """
    conn = get_connection()
    conn.execute(
        """UPDATE regulatory_events SET
            event_type = ?,
            summary_ru = ?,
            status = ?,
            status_date = ?,
            confidence = ?,
            evidence_snippet = ?,
            analyzed_at = ?
        WHERE id = ?""",
        (
            fields.get("event_type"),
            fields.get("summary_ru"),
            fields.get("status"),
            fields.get("status_date"),
            fields.get("confidence"),
            fields.get("evidence_snippet"),
            datetime.utcnow().isoformat(),
            reg_id,
        ),
    )
    conn.commit()
    conn.close()


# ── Institutions ─────────────────────────────────────────────────

def upsert_institution(
    name: str,
    inst_type: str | None = None,
    country: str | None = None,
    profile_ru: str | None = None,
    typical_instruments=None,
    uz_portfolio_note: str | None = None,
):
    """Создаёт/обновляет институт (UNIQUE по name). typical_instruments → JSON."""
    if isinstance(typical_instruments, (list, dict)):
        instruments = json.dumps(typical_instruments, ensure_ascii=False)
    elif isinstance(typical_instruments, str) and typical_instruments.strip():
        instruments = typical_instruments
    else:
        instruments = None

    conn = get_connection()
    conn.execute(
        """INSERT INTO institutions
               (name, inst_type, country, profile_ru, typical_instruments,
                uz_portfolio_note, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(name) DO UPDATE SET
               inst_type = excluded.inst_type,
               country = excluded.country,
               profile_ru = excluded.profile_ru,
               typical_instruments = excluded.typical_instruments,
               uz_portfolio_note = excluded.uz_portfolio_note,
               updated_at = excluded.updated_at""",
        (
            name,
            inst_type,
            country,
            profile_ru,
            instruments,
            uz_portfolio_note,
            datetime.utcnow().isoformat(),
        ),
    )
    conn.commit()
    conn.close()


# ── Sources ──────────────────────────────────────────────────────

def upsert_source(
    name: str,
    url: str | None = None,
    source_type: str | None = None,
    cadence: str | None = None,
):
    """Создаёт/обновляет источник (UNIQUE по name). last_ok_at/last_status не трогает."""
    conn = get_connection()
    conn.execute(
        """INSERT INTO sources (name, url, source_type, cadence)
           VALUES (?, ?, ?, ?)
           ON CONFLICT(name) DO UPDATE SET
               url = excluded.url,
               source_type = excluded.source_type,
               cadence = excluded.cadence""",
        (name, url, source_type, cadence),
    )
    conn.commit()
    conn.close()


def record_source_status(name: str, ok: bool, note: str | None = None):
    """Healthcheck: фиксирует исход прогона источника.

    При ok=True пишет время в last_ok_at; last_status — короткая метка ('ok' / note).
    Источник должен быть заранее заведён upsert_source(); если нет — создаём пустую запись.
    """
    status = note if note else ("ok" if ok else "error")
    now = datetime.utcnow().isoformat()
    conn = get_connection()
    # Гарантируем наличие строки (источник мог не попасть в seed).
    conn.execute("INSERT OR IGNORE INTO sources (name) VALUES (?)", (name,))
    if ok:
        conn.execute(
            "UPDATE sources SET last_ok_at = ?, last_status = ? WHERE name = ?",
            (now, status, name),
        )
    else:
        conn.execute(
            "UPDATE sources SET last_status = ? WHERE name = ?",
            (status, name),
        )
    conn.commit()
    conn.close()


# ── Seeding (institutions + sources) ─────────────────────────────
#
# Факты и цифры — ТОЛЬКО из исследовательских файлов:
#   ~/cpr-system-docs/_research/foreign-credit.md
#   ~/cpr-system-docs/projects/finance/03-research.md
# Ничего не выдумано; где в исследовании нет точной цифры — note без цифры.

# (name, inst_type, country, profile_ru, typical_instruments, uz_portfolio_note)
SEED_INSTITUTIONS = [
    (
        "EBRD",
        "mdb",
        "Europe (multilateral)",
        "Европейский банк реконструкции и развития. Кредитует преимущественно частный сектор; "
        "для среднего бизнеса работает не напрямую, а через кредитные линии в банках-партнёрах.",
        ["direct loan", "credit_line via local banks", "equity"],
        "Рекордные >$1 млрд инвестиций в 2025; Узбекистан — крупнейший получатель средств ЕБРР шестой год "
        "подряд. Структура 2025: >45% устойчивая инфраструктура, 39% кредитные линии местным банкам, "
        "16% прямое финансирование; 84% кредитов частному сектору. В 2024 — €938 млн, накопленные >€5 млрд.",
    ),
    (
        "IFC",
        "mdb",
        "USA / global (World Bank Group)",
        "Международная финансовая корпорация (Группа Всемирного банка). Финансирует частный сектор; "
        "все проекты обязательно раскрываются на disclosures.ifc.org.",
        ["direct loan", "equity", "credit_line via local banks", "advisory"],
        "Портфель в Узбекистане ~$1,0 млрд (ВИЭ и накопители, ритейл, пищепром и упаковка, МСП, "
        "жилфинансирование). Сделки: до $18 млн (первый завод алюминиевых банок), $40 млн DAVR-Bank, "
        "$75 млн SQB (в сумах). Advisory/upstream >$30 млн.",
    ),
    (
        "ADB",
        "mdb",
        "Asia (multilateral)",
        "Азиатский банк развития. Стратегия партнёрства 2024–2028: зелёная экономика, развитие частного "
        "сектора, человеческий капитал; ведёт суверенные и несуверенные проекты.",
        ["policy-based loan", "direct loan", "credit_line via local banks"],
        "Сделки: $300 млн policy-based на ММСП (из них $100 млн на льготных условиях), $50 млн SQB, "
        "$20 млн Hamkorbank (ММСП + агро), $250 млн зелёный инклюзивный рост. Несуверенные: Bash 2 Wind "
        "(2025), Samarkand 1 Solar PV + BESS (2024), готовится Kungrad Wind + BESS.",
    ),
    (
        "JICA",
        "dfi",
        "Japan",
        "Японское агентство международного сотрудничества. Двусторонний институт развития: ODA-кредиты "
        "правительству и Private Sector Investment Finance, часто через финансовые институты.",
        ["ODA loan", "private sector investment finance", "credit_line via local banks"],
        "$25 млн банку Ipak Yuli (финансовая инклюзия ММСП, софинансирование с IFC, подписан 22.12.2025); "
        "ODA-кредит правительству (17.12.2025) на животноводство и продбезопасность через финансовые "
        "институты.",
    ),
    (
        "US DFC",
        "dfi",
        "USA",
        "U.S. International Development Finance Corporation (преемник OPIC). Американский институт развития; "
        "его деятельность зависит от waiver по поправке Джексона-Вэника.",
        ["loan", "guarantee", "equity", "political risk insurance"],
        "Исторически DFC/OPIC выдал Узбекистану ~$231 млн; последний проект — 2011. На начало 2025 "
        "рассматривает новые заявки (фактическое возвращение на рынок). Статус каналов на 2026 — требует "
        "уточнения.",
    ),
    (
        "US EXIM",
        "eca",
        "USA",
        "Экспортно-кредитное агентство США (Эксимбанк). Финансирует экспортные сделки; работает с "
        "Узбекистаном благодаря действующему waiver по Джексону-Вэнику — при его непродлении блокируется "
        "первым.",
        ["export credit", "guarantee", "direct loan"],
        "06.11.2025 в Вашингтоне (в присутствии президента Мирзиёева) МИПТ РУз и US EXIM обменялись "
        "соглашением о финансировании совместных проектов: энергетика, критические минералы, транспорт, "
        "сельское хозяйство, IT; обсуждалось участие в обновлении авиапарка (Boeing). Февраль 2026 — "
        "формализован совместный инвестмеханизм.",
    ),
    (
        "World Bank",
        "mdb",
        "USA / global",
        "Группа Всемирного банка. Финансы по стране публикуются на financesone.worldbank.org; в группу "
        "входит IFC (см. отдельную запись).",
        ["IBRD/IDA loan", "credit", "guarantee"],
        "Финансы Группы ВБ по Узбекистану раскрываются на financesone.worldbank.org/countries/uzbekistan "
        "(точная страновая цифра по Группе ВБ в исследовании не приведена).",
    ),
    (
        "AIIB",
        "mdb",
        "Asia (multilateral)",
        "Азиатский банк инфраструктурных инвестиций. Многосторонний банк развития, упомянут как источник "
        "мониторинга проектных раскрытий.",
        ["direct loan", "co-financing"],
        "Конкретные узбекистанские объёмы AIIB в исследовательских файлах не приведены; источник заведён "
        "для мониторинга проектных раскрытий (требует уточнения).",
    ),
    (
        "IsDB",
        "mdb",
        "Multilateral (Islamic Development Bank)",
        "Исламский банк развития. Многосторонний институт развития; заведён для мониторинга проектных "
        "раскрытий.",
        ["islamic finance", "direct loan", "co-financing"],
        "Конкретные узбекистанские объёмы IsDB в исследовательских файлах не приведены; источник заведён "
        "для мониторинга проектных раскрытий (требует уточнения).",
    ),
    (
        "OECD export-credit ECA framework",
        "eca",
        "OECD (framework)",
        "Рамка ОЭСР по официально поддерживаемым экспортным кредитам (Arrangement). Страновая "
        "классификация рисков задаёт минимальные страховые премии для национальных ЭКА.",
        ["country risk classification", "minimum premium rates", "ECA-backed export credit"],
        "Узбекистан — категория 5 (шкала 0–7; на 30.01.2026). Апгрейд с 6 до 5 существенно снизил "
        "страховые премии по кредитам под гарантии ЭКА; практически покупка узбекской компанией "
        "европейского/азиатского оборудования финансируется под страховку ЭКА поставщика по премиям "
        "категории 5.",
    ),
]


# Источники Part 1 (внешнее финансирование).
# (name, url, source_type, cadence)
SEED_SOURCES = [
    # INSTITUTIONAL (tier A, deals)
    ("IFC project disclosures", "https://disclosures.ifc.org/", "web", "daily"),
    ("ADB projects Uzbekistan", "https://www.adb.org/projects?countries=uzbekistan", "web", "daily"),
    ("EBRD projects Uzbekistan", "https://www.ebrd.com/bin/ebrd_dxp/filterlistservlet?parentPath=/content/ebrd_dxp/uk/en/home/work-with-us/projects&cardType=project&currentPage=1&sortBy=newest-first&countryFilters=%7B%22country-filter%22%3A%5B%22ebrd%3Acountries%2Fuzbekistan%22%5D%7D", "web", "daily"),
    ("World Bank projects Uzbekistan", "https://projects.worldbank.org/en/projects-operations/projects-list?countrycode_exact=UZ", "web", "daily"),
    ("AIIB projects", "https://www.aiib.org/en/projects/list/.content/all-projects-data.js", "web", "daily"),
    ("IsDB projects", "https://www.isdb.org/projects", "web", "daily"),
    ("JICA news", "https://www.jica.go.jp/english/information/press/2026/index.html", "web", "daily"),
    ("US DFC press", "https://www.dfc.gov/rss.xml", "web", "daily"),
    ("US EXIM news", "https://www.exim.gov/news/press-releases", "web", "daily"),
    # REGULATORY (tier A, regulatory_events)
    ("congress.gov Uzbekistan PNTR / Jackson-Vanik", "https://www.congress.gov/search?q=Uzbekistan%20normal%20trade%20relations", "web", "daily"),
    ("OECD country risk classification", "https://www.oecd.org/en/topics/sub-issues/export-credit-risks/country-risk-classification.html", "web", "daily"),
]


def seed_institutions() -> int:
    """Заполняет таблицу institutions фактами из исследований. Возвращает кол-во записей."""
    for (name, inst_type, country, profile_ru, instruments, note) in SEED_INSTITUTIONS:
        upsert_institution(
            name=name,
            inst_type=inst_type,
            country=country,
            profile_ru=profile_ru,
            typical_instruments=instruments,
            uz_portfolio_note=note,
        )
    return len(SEED_INSTITUTIONS)


def seed_sources() -> int:
    """Заполняет таблицу sources списком Part 1. Возвращает кол-во записей."""
    for (name, url, source_type, cadence) in SEED_SOURCES:
        upsert_source(name=name, url=url, source_type=source_type, cadence=cadence)
    return len(SEED_SOURCES)


# ── Programs (возможности финансирования) ────────────────────────

def _program_external_id(p: dict) -> str:
    import hashlib
    key = f"{p.get('provider','')}|{p.get('apply_via','')}|{p.get('title','')}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def upsert_program(p: dict) -> None:
    """Идемпотентно пишет программу (дедуп по external_id = hash provider+apply_via+title).
    target_segment принимает list (сериализуется в JSON)."""
    seg = p.get("target_segment")
    if isinstance(seg, (list, dict)):
        seg = json.dumps(seg, ensure_ascii=False)
    conn = get_connection()
    conn.execute(
        """INSERT INTO programs
           (external_id, title, provider, apply_via, apply_channel_type,
            target_segment, instrument, collateral_required, collateral_note,
            feasibility_study_required, amount_min, amount_max, amount_currency,
            rate_note, tenor_note, eligibility, how_to_apply, summary_ru,
            source_url, confidence, evidence_snippet, status, collected_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(external_id) DO UPDATE SET
            title=excluded.title, provider=excluded.provider,
            apply_via=excluded.apply_via, apply_channel_type=excluded.apply_channel_type,
            target_segment=excluded.target_segment, instrument=excluded.instrument,
            collateral_required=excluded.collateral_required, collateral_note=excluded.collateral_note,
            feasibility_study_required=excluded.feasibility_study_required,
            amount_min=excluded.amount_min, amount_max=excluded.amount_max,
            amount_currency=excluded.amount_currency, rate_note=excluded.rate_note,
            tenor_note=excluded.tenor_note, eligibility=excluded.eligibility,
            how_to_apply=excluded.how_to_apply, summary_ru=excluded.summary_ru,
            source_url=excluded.source_url, confidence=excluded.confidence,
            evidence_snippet=excluded.evidence_snippet, status=excluded.status""",
        (
            _program_external_id(p), p["title"], p.get("provider"), p.get("apply_via"),
            p.get("apply_channel_type"), seg, p.get("instrument"),
            p.get("collateral_required"), p.get("collateral_note"),
            p.get("feasibility_study_required"), p.get("amount_min"), p.get("amount_max"),
            p.get("amount_currency"), p.get("rate_note"), p.get("tenor_note"),
            p.get("eligibility"), p.get("how_to_apply"), p.get("summary_ru"),
            p.get("source_url"), p.get("confidence"), p.get("evidence_snippet"),
            p.get("status", "unverified"), datetime.utcnow().isoformat(),
        ),
    )
    conn.commit()
    conn.close()


def get_programs(segment: str | None = None, no_collateral: bool = False,
                 no_feasibility: bool = False, limit: int = 50) -> list[dict]:
    """Матчинг программ под профиль клиента. segment — тег из target_segment
    (agri/dehkan/women/msme/exporter/startup/green); no_collateral — только без
    залога или с гарантией-заменителем; no_feasibility — без ТЭО / упрощённое."""
    where, params = ["1=1"], []
    if segment:
        where.append("target_segment LIKE ?")
        params.append(f'%"{segment}"%')
    if no_collateral:
        where.append("collateral_required IN ('no','partial','guarantee_substitutes')")
    if no_feasibility:
        where.append("feasibility_study_required IN ('no','simplified')")
    conn = get_connection()
    rows = conn.execute(
        f"SELECT * FROM programs WHERE {' AND '.join(where)} "
        f"ORDER BY (confidence='A') DESC, title LIMIT ?",
        (*params, limit),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# Сид-каталог: РЕАЛЬНЫЕ программы из ресёрча (июнь 2026), сегмент агро/дехкане.
# ⚠️ status='unverified' и confidence отражают источник; условия консультант
# ВСЕГДА финально сверяет в банке (страницы продуктов меняются). source_url —
# для проверки. Это MVP-каталог; далее наполняется краулерами (programs.py).
SEED_PROGRAMS = [
    {
        "title": "Агролизинг сельхозтехники (Agrobank)",
        "provider": "Agrobank / нац. программа", "apply_via": "Agrobank",
        "apply_channel_type": "leasing", "target_segment": ["agri", "dehkan"],
        "instrument": "leasing", "collateral_required": "no",
        "collateral_note": "Обеспечение — сам предмет лизинга (техника), отдельный залог не требуется.",
        "feasibility_study_required": "simplified",
        "amount_currency": "UZS", "rate_note": "≈18% минус субсидия до 8%",
        "tenor_note": "до 10 лет, льготный период до 2 лет",
        "eligibility": "Фермеры и агропредприятия — покупка сельхозтехники в лизинг.",
        "how_to_apply": "Заявка в Agrobank; оформление ускоренное (по сообщениям — до 3 часов).",
        "source_url": "https://agrobank.uz", "confidence": "B",
        "summary_ru": "Лизинг техники без отдельного залога, со субсидией ставки — базовый инструмент для дехкан.",
    },
    {
        "title": "Кредит на основе денежных переводов (IFAD + EU, через Hamkorbank)",
        "provider": "IFAD + Евросоюз", "apply_via": "Hamkorbank",
        "apply_channel_type": "bank", "target_segment": ["agri", "dehkan", "rural"],
        "instrument": "loan", "collateral_required": "no",
        "collateral_note": "Платёжеспособность подтверждается денежными переводами мигрантов, не классическим залогом.",
        "feasibility_study_required": "unknown",
        "eligibility": "Семьи трудовых мигрантов в сельской местности; агро, агропереработка, сельские услуги.",
        "how_to_apply": "Через Hamkorbank (программа запущена 03.2026).",
        "source_url": "https://hamkorbank.uz", "confidence": "B",
        "summary_ru": "Новинка 2026: переводы вместо залога — для сельских семей мигрантов.",
    },
    {
        "title": "Госфонд поддержки предпринимательства — поручительство (замена залога)",
        "provider": "Государственный фонд поддержки предпринимательства",
        "apply_via": "банки-партнёры", "apply_channel_type": "gov_fund",
        "target_segment": ["agri", "dehkan", "msme"], "instrument": "guarantee",
        "collateral_required": "partial",
        "collateral_note": "Поручительство покрывает до 50% кредита — непокрытую залогом часть.",
        "feasibility_study_required": "unknown",
        "amount_max": 500000, "amount_currency": "USD",
        "rate_note": "плюс компенсация процентов до 40% ставки ЦБ",
        "eligibility": "МСБ и агро (теплицы, животноводство, садоводство, переработка) с нехваткой залога.",
        "how_to_apply": "Через банк-партнёр при подаче на кредит — банк запрашивает поручительство фонда.",
        "source_url": "https://president.uz/ru/lists/view/930", "confidence": "A",
        "summary_ru": "Ключевой механизм «нет залога»: государство ручается за половину кредита.",
    },
    {
        "title": "Фонд поддержки фермеров (Mikrokreditbank)",
        "provider": "Mikrokreditbank", "apply_via": "Mikrokreditbank",
        "apply_channel_type": "bank", "target_segment": ["agri", "dehkan"],
        "instrument": "loan", "collateral_required": "yes",
        "feasibility_study_required": "unknown",
        "amount_max": 300000000, "amount_currency": "UZS",
        "rate_note": "≈17,5%", "tenor_note": "3–7 лет",
        "eligibility": "Фермеры; целевое финансирование сельхоздеятельности.",
        "how_to_apply": "Онлайн-заявка oilakredit.uz.",
        "source_url": "https://oilakredit.uz", "confidence": "B",
        "summary_ru": "Профильный фермерский кредит МКБ; залог требуется.",
    },
    {
        "title": "ADB Horticulture / Livestock Value Chain — субкредиты фермерам",
        "provider": "Asian Development Bank (ADB)",
        "apply_via": "банки-партнёры (Asaka, Davr, Ipak Yuli, Ipoteka, NBU, Turon, SQB)",
        "apply_channel_type": "bank", "target_segment": ["agri", "dehkan"],
        "instrument": "credit_line", "collateral_required": "unknown",
        "feasibility_study_required": "unknown",
        "eligibility": "Участники цепочек добавленной стоимости в садоводстве/животноводстве.",
        "how_to_apply": "Через банк-партнёр программы ADB.",
        "source_url": "https://www.adb.org", "confidence": "B",
        "summary_ru": "Линия ADB на агроцепочки, доходит до фермера через банки-партнёры.",
    },
    {
        "title": "Ipak Yuli «Ishonch» — кредит без залога недвижимости",
        "provider": "Ipak Yuli Bank", "apply_via": "Ipak Yuli Bank",
        "apply_channel_type": "bank", "target_segment": ["agri", "msme", "trade"],
        "instrument": "loan", "collateral_required": "no",
        "collateral_note": "Вместо твёрдого залога недвижимости — страховой полис + поручительство.",
        "feasibility_study_required": "simplified",
        "amount_max": 100000000, "amount_currency": "UZS",
        "rate_note": "от ~30% (сум) / ~14% (валюта)", "tenor_note": "решение до 3 дней",
        "eligibility": "МСБ, торговля, агро.",
        "how_to_apply": "Заявка в Ipak Yuli Bank.",
        "source_url": "https://ipakyulibank.uz", "confidence": "B",
        "summary_ru": "Без залога недвижимости (страховка+поручительство), быстрое решение.",
    },
    {
        "title": "GEFF II (EBRD) — зелёный агрокредит + грант-кэшбэк",
        "provider": "EBRD (GEFF II)", "apply_via": "Hamkorbank / Ipak Yuli",
        "apply_channel_type": "bank", "target_segment": ["agri", "green", "msme"],
        "instrument": "loan", "collateral_required": "unknown",
        "collateral_note": "Залог по правилам банка-партнёра; простые технологии из Green Technology Selector — без доп. техэкспертизы.",
        "feasibility_study_required": "simplified",
        "rate_note": "льготный + co-investment grant (частичный кэшбэк)",
        "eligibility": "Покупка энергоэффективной/зелёной техники и решений (вкл. агро).",
        "how_to_apply": "Через банк-партнёр GEFF; подбор техники в Green Technology Selector.",
        "source_url": "https://ebrdgeff.com/uzbekistan-geff2/", "confidence": "B",
        "summary_ru": "Зелёный кредит с грантом-кэшбэком; для агротехники тоже подходит.",
    },
    {
        "title": "Лизинг МСБ (Uzbek Leasing International + IFC)",
        "provider": "IFC + Uzbek Leasing International (ULI)", "apply_via": "Uzbek Leasing International",
        "apply_channel_type": "leasing", "target_segment": ["agri", "msme", "green"],
        "instrument": "leasing", "collateral_required": "no",
        "collateral_note": "Обеспечение — предмет лизинга.",
        "feasibility_study_required": "unknown",
        "eligibility": "МСБ, в т.ч. агро; ~35% портфеля — климатическое финансирование.",
        "how_to_apply": "Напрямую в ULI (отдельная заявка в IFC не нужна).",
        "source_url": "https://www.ifc.org", "confidence": "B",
        "summary_ru": "Лизинг для МСБ под фондирование IFC; залог — сам предмет лизинга.",
    },
]


def seed_programs() -> int:
    """Заполняет каталог программ MVP-набором из ресёрча. Идемпотентно."""
    for p in SEED_PROGRAMS:
        upsert_program(p)
    return len(SEED_PROGRAMS)


if __name__ == "__main__":
    init_db()
    n_inst = seed_institutions()
    n_src = seed_sources()
    print(f"init_db ok · institutions seeded: {n_inst} · sources seeded: {n_src}")

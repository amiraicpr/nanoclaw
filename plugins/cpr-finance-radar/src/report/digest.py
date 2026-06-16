#!/usr/bin/env python3
"""
CPR amir-finance — детерминированный ДАЙДЖЕСТ внешнего финансирования.

build_digest(hours=24) формирует русскоязычный текстовый блок:
  🆕 Новые сделки (24ч)  — строки deals, где analyzed_at ИЛИ collected_at
                           попали в окно И is_finance_deal=1.
  ⚖️ Регуляторика        — regulatory_events в том же окне.

Чистый stdlib + sqlite3, БД открывается ТОЛЬКО для чтения (mode=ro).
Никогда не пишет в БД.

Разрешение пути к БД (в этом порядке):
  1. env FINANCE_DB
  2. аргумент db_path / --db
  3. дефолт — host-путь.

Usage:
  python3 digest.py [--hours 24] [--db /path/cpr_finance.db]
"""
import argparse
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone

# Дефолтный host-путь к БД (в контейнере переопределяется через FINANCE_DB).
DEFAULT_DB = "/Users/amirai/nanoclaw/plugins/cpr-finance-radar/data/cpr_finance.db"

# Человекочитаемые названия уровней доверия.
CONFIDENCE_LABEL = {
    "A": "A · офиц. раскрытие",
    "B": "B · деловые СМИ",
    "C": "C · Telegram",
}


def resolve_db(db_path=None):
    """env FINANCE_DB → аргумент → дефолт."""
    return os.environ.get("FINANCE_DB") or db_path or DEFAULT_DB


def connect_ro(db_path):
    """Открыть БД строго read-only через URI."""
    return sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)


def _parse_ts(ts):
    """Разобрать ISO-таймстамп; вернуть aware datetime в UTC или None."""
    if not ts:
        return None
    try:
        t = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        return t.astimezone(timezone.utc)
    except Exception:
        return None


def _fmt_amount(value, currency):
    """Сумма сделки, если она явно указана; иначе пустая строка."""
    if value is None:
        return ""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return ""
    if v == int(v):
        num = f"{int(v):,}".replace(",", " ")
    else:
        num = f"{v:,.2f}".replace(",", " ")
    cur = (currency or "").strip()
    return f"{num} {cur}".strip()


def _fmt_sectors(sector_tags):
    """sector_tags хранится как JSON-массив; вернуть 'a, b, c'."""
    if not sector_tags:
        return ""
    try:
        arr = json.loads(sector_tags)
        if isinstance(arr, list):
            return ", ".join(str(x) for x in arr if x)
    except Exception:
        pass
    return str(sector_tags)


def _has_column(con, table, column):
    try:
        cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
        return column in cols
    except Exception:
        return False


def build_digest(hours=24, db_path=None):
    """
    Вернуть готовый текстовый блок дайджеста на русском.

    Окно: [now - hours, now] по UTC. Сделка попадает в окно, если
    analyzed_at ИЛИ collected_at внутри окна. is_finance_deal=1 обязательно.
    """
    path = resolve_db(db_path)
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=hours)

    lines = []
    lines.append(f"📊 ФИНАНСОВЫЙ РАДАР — дайджест за {hours}ч")
    lines.append(f"(окно: с {cutoff:%Y-%m-%d %H:%M} по {now:%Y-%m-%d %H:%M} UTC)")
    lines.append("")

    try:
        con = connect_ro(path)
    except Exception as e:
        lines.append(f"⚠️ Не удалось открыть БД ({path}): {e}")
        return "\n".join(lines)

    try:
        # ---------- 🆕 Новые сделки ----------
        deal_rows = con.execute(
            """
            SELECT lender, borrower, intermediary_bank, deal_type,
                   amount_value, amount_currency, sector_tags, channel,
                   availability_for_business, confidence, url, title,
                   analyzed_at, collected_at, published_at
            FROM deals
            WHERE is_finance_deal = 1
            ORDER BY COALESCE(analyzed_at, collected_at) DESC
            """
        ).fetchall()

        new_deals = []
        for r in deal_rows:
            (lender, borrower, interm, dtype, amt_v, amt_c, sectors, channel,
             avail, conf, url, title, analyzed_at, collected_at, _pub) = r
            t = _parse_ts(analyzed_at) or _parse_ts(collected_at)
            if t is None or t < cutoff:
                continue
            new_deals.append(r)

        lines.append(f"🆕 Новые сделки ({hours}ч) — {len(new_deals)}")
        if not new_deals:
            lines.append("  Новых сделок за период нет.")
        else:
            for r in new_deals:
                (lender, borrower, interm, dtype, amt_v, amt_c, sectors,
                 channel, avail, conf, url, title, *_rest) = r
                lender = (lender or "?").strip()
                target = (borrower or "").strip()
                interm = (interm or "").strip()
                # lender → borrower (через intermediary, если есть)
                if target and interm:
                    flow = f"{lender} → {target} (через {interm})"
                elif target:
                    flow = f"{lender} → {target}"
                elif interm:
                    flow = f"{lender} → (через {interm})"
                else:
                    flow = lender
                head = f"• {flow}"
                if dtype:
                    head += f" — {dtype}"
                amount = _fmt_amount(amt_v, amt_c)
                if amount:
                    head += f", {amount}"
                lines.append(head)

                sect = _fmt_sectors(sectors)
                if sect:
                    lines.append(f"    сектор: {sect}")
                if channel:
                    lines.append(f"    канал: {channel}")
                if avail:
                    lines.append(f"    для бизнеса UZ: {avail}")
                conf_label = CONFIDENCE_LABEL.get((conf or "").strip(), conf or "—")
                lines.append(f"    достоверность: {conf_label}")
                if url:
                    lines.append(f"    источник: {url}")

        lines.append("")

        # ---------- ⚖️ Регуляторика ----------
        has_pub = _has_column(con, "regulatory_events", "published_at")
        order_col = "COALESCE(status_date, published_at, collected_at)" if has_pub \
            else "COALESCE(status_date, collected_at)"
        reg_rows = con.execute(
            f"""
            SELECT event_type, title, status, status_date, url,
                   confidence, analyzed_at, collected_at,
                   {'published_at' if has_pub else 'NULL'} AS published_at
            FROM regulatory_events
            ORDER BY {order_col} DESC
            """
        ).fetchall()

        new_reg = []
        for r in reg_rows:
            (etype, title, status, sdate, url, conf, analyzed_at,
             collected_at, published_at) = r
            t = (_parse_ts(analyzed_at) or _parse_ts(published_at)
                 or _parse_ts(sdate) or _parse_ts(collected_at))
            if t is None or t < cutoff:
                continue
            new_reg.append(r)

        lines.append(f"⚖️ Регуляторика — {len(new_reg)}")
        if not new_reg:
            lines.append("  Изменений в регуляторном статусе за период нет.")
        else:
            for r in new_reg:
                (etype, title, status, sdate, url, conf, *_rest) = r
                etype = (etype or "—").strip()
                head = f"• [{etype}]"
                if title:
                    head += f" {title}"
                lines.append(head)
                if status:
                    line = f"    статус: {status}"
                    if sdate:
                        line += f" (на {sdate})"
                    lines.append(line)
                elif sdate:
                    lines.append(f"    дата: {sdate}")
                if url:
                    lines.append(f"    источник: {url}")
    finally:
        con.close()

    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="CPR finance radar — 24h digest")
    ap.add_argument("--hours", type=int, default=24, help="размер окна в часах")
    ap.add_argument("--db", help="путь к cpr_finance.db (иначе FINANCE_DB или дефолт)")
    args = ap.parse_args()
    print(build_digest(hours=args.hours, db_path=args.db))


if __name__ == "__main__":
    main()

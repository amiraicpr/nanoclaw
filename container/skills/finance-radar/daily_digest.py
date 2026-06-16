#!/usr/bin/env python3
"""
CPR amir-finance — суточный ДАЙДЖЕСТ (self-contained, для контейнера).

Этот скрипт НЕ импортирует ничего из плагина — он самодостаточен и
повторяет логику build_digest(), читая смонтированную read-only БД.
Агент запускает ИМЕННО ЭТОТ скрипт для детерминированного блока
ежедневного отчёта.

Чистый stdlib + sqlite3. БД открывается ТОЛЬКО для чтения (mode=ro).
Никогда не пишет в БД.

Разрешение пути к БД: env FINANCE_DB → --db → дефолт (host-путь).

Usage:
  python3 daily_digest.py [--hours 24] [--db /path/cpr_finance.db]
"""
import argparse
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone

# Кандидаты по умолчанию: примонтированный путь в контейнере amir-finance
# (RO-mount finance-data) → host-путь плагина. Берётся первый существующий.
_DEFAULT_CANDIDATES = [
    "/workspace/extra/finance-data/cpr_finance.db",
    "/Users/amirai/nanoclaw/plugins/cpr-finance-radar/data/cpr_finance.db",
]
DEFAULT_DB = next((p for p in _DEFAULT_CANDIDATES if os.path.exists(p)), _DEFAULT_CANDIDATES[-1])

CONFIDENCE_LABEL = {
    "A": "A · офиц. раскрытие",
    "B": "B · деловые СМИ",
    "C": "C · Telegram",
}


def resolve_db(db_path=None):
    return os.environ.get("FINANCE_DB") or db_path or DEFAULT_DB


def connect_ro(db_path):
    return sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)


def _parse_ts(ts):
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
    if value is None:
        return ""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return ""
    num = f"{int(v):,}".replace(",", " ") if v == int(v) else f"{v:,.2f}".replace(",", " ")
    return f"{num} {(currency or '').strip()}".strip()


def _fmt_sectors(sector_tags):
    if not sector_tags:
        return ""
    try:
        arr = json.loads(sector_tags)
        if isinstance(arr, list):
            return ", ".join(str(x) for x in arr if x)
    except Exception:
        pass
    return str(sector_tags)


def _cell(value, maxlen=None):
    """Sanitize a value for a GFM table cell: no newlines, no bare pipes."""
    s = ("" if value is None else str(value)).replace("\n", " ").replace("|", "/").strip()
    if maxlen and len(s) > maxlen:
        s = s[: maxlen - 1].rstrip() + "…"
    return s or "—"


def _short_sector(sector_tags):
    s = _fmt_sectors(sector_tags)
    if not s:
        return "—"
    return _cell(s.split(",")[0], 26)


def _is_usd(currency):
    return not currency or str(currency).strip().upper() in ("USD", "")


def _fmt_amount_short(value, currency):
    """Compact money for tables: $500M, $1.2B, $950, 12M EUR."""
    if value is None:
        return "—"
    try:
        v = float(value)
    except (TypeError, ValueError):
        return "—"
    cur = (str(currency).strip().upper() if currency else "USD") or "USD"
    pre, suf = ("$", "") if cur == "USD" else ("", f" {cur}")
    a = abs(v)
    if a >= 1e9:
        body = f"{v / 1e9:.2f}".rstrip("0").rstrip(".") + "B"
    elif a >= 1e6:
        body = f"{v / 1e6:.0f}M"
    elif a >= 1e3:
        body = f"{v / 1e3:.0f}k"
    else:
        body = f"{v:.0f}"
    return f"{pre}{body}{suf}"


def _has_column(con, table, column):
    try:
        cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
        return column in cols
    except Exception:
        return False


def build_digest(hours=24, db_path=None):
    path = resolve_db(db_path)
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=hours)

    try:
        con = connect_ro(path)
    except Exception as e:
        return f"# 📊 Финансовый радар\n\n⚠️ Не удалось открыть БД ({path}): {e}"

    try:
        # ---------- собрать сделки за окно ----------
        deal_rows = con.execute(
            """
            SELECT lender, borrower, intermediary_bank, deal_type,
                   amount_value, amount_currency, sector_tags, channel,
                   availability_for_business, confidence, url, title,
                   analyzed_at, collected_at
            FROM deals
            WHERE is_finance_deal = 1
            ORDER BY COALESCE(analyzed_at, collected_at) DESC
            """
        ).fetchall()

        new_deals = []
        for r in deal_rows:
            t = _parse_ts(r[12]) or _parse_ts(r[13])
            if t is None or t < cutoff:
                continue
            new_deals.append(r)

        # ---------- собрать регуляторику за окно ----------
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
            t = (_parse_ts(r[6]) or _parse_ts(r[8]) or _parse_ts(r[3]) or _parse_ts(r[7]))
            if t is None or t < cutoff:
                continue
            new_reg.append(r)
    finally:
        con.close()

    # ================= рендер (Rich Markdown) =================
    # Объём суммируем только по сделкам с раскрытой суммой в USD (смешивать
    # валюты/единицы нельзя). Часть сделок суммы не раскрывает — это отражаем
    # честно («—» в ячейке, подпись «раскрыто N/Всего»), а не как $0.
    disclosed = sum(1 for r in new_deals if r[4] is not None and _is_usd(r[5]))
    total_usd = sum(
        float(r[4]) for r in new_deals
        if r[4] is not None and _is_usd(r[5])
    ) if new_deals else 0.0

    lines = [
        "# 📊 Финансовый радар",
        "",
        f"**Окно:** {cutoff:%d.%m.%Y} – {now:%d.%m.%Y} · "
        f"**сделок:** {len(new_deals)} · "
        f"**раскрытый объём:** ≈ {_fmt_amount_short(total_usd, 'USD')} "
        f"(по {disclosed} из {len(new_deals)})",
        "",
    ]

    if not new_deals:
        lines.append("_Новых сделок за период нет._")
    else:
        # --- сводка по кредиторам (сортируем по числу сделок — это надёжный
        #     сигнал; объём показываем где раскрыт, иначе «—») ---
        agg = {}
        for r in new_deals:
            lender = (r[0] or "?").strip() or "?"
            e = agg.setdefault(lender, [0, 0.0])
            e[0] += 1
            if r[4] is not None and _is_usd(r[5]):
                e[1] += float(r[4])
        by_lender = sorted(agg.items(), key=lambda kv: (kv[1][0], kv[1][1]), reverse=True)
        if len(by_lender) > 1:
            lines.append("## Кто кредитует")
            lines.append("")
            lines.append("| Кредитор | Сделок | Раскрытый объём |")
            lines.append("|:---------|------:|------:|")
            for lender, (cnt, vol) in by_lender:
                vol_str = _fmt_amount_short(vol, "USD") if vol > 0 else "—"
                lines.append(f"| {_cell(lender, 24)} | {cnt} | {vol_str} |")
            lines.append(f"| **Итого** | **{len(new_deals)}** | **≈ {_fmt_amount_short(total_usd, 'USD')}** |")
            lines.append("")

        # --- таблица топ-сделок по объёму ---
        ranked = sorted(new_deals, key=lambda x: (x[4] or 0), reverse=True)
        TOP = 15
        top = ranked[:TOP]
        lines.append("## Крупнейшие сделки (по раскрытой сумме)"
                     + (f" — топ-{len(top)} из {len(new_deals)}" if len(new_deals) > len(top) else ""))
        lines.append("")
        lines.append("| Кредитор | Заёмщик | Тип | Сумма | Сектор |")
        lines.append("|:---------|:--------|:----|------:|:-------|")
        for r in top:
            lender, borrower, interm, dtype, amt_v, amt_c, sectors = r[0], r[1], r[2], r[3], r[4], r[5], r[6]
            tgt = (borrower or interm or "—")
            lines.append(
                f"| {_cell(lender, 18)} | {_cell(tgt, 22)} | {_cell(dtype, 12)} | "
                f"{_fmt_amount_short(amt_v, amt_c)} | {_short_sector(sectors)} |"
            )
        lines.append("")

        # --- полный список (сворачиваемый), сгруппирован по кредитору ---
        if len(new_deals) > len(top):
            CAP = 60  # держим сообщение в пределах rich-лимитов
            lines.append(f"<details><summary>📋 Все сделки за период ({len(new_deals)}) — по кредиторам</summary>")
            lines.append("")
            grouped = {}
            for r in ranked:
                grouped.setdefault((r[0] or "?").strip() or "?", []).append(r)
            shown = 0
            for lender, _vol in by_lender:
                rows = grouped.get(lender, [])
                if not rows:
                    continue
                lines.append(f"**{_cell(lender)}** ({len(rows)})")
                for r in rows:
                    if shown >= CAP:
                        break
                    borrower, interm, dtype, amt_v, amt_c, sectors, avail, conf, url = \
                        r[1], r[2], r[3], r[4], r[5], r[6], r[8], r[9], r[10]
                    tgt = (borrower or "").strip() or (f"(через {interm})" if interm else "—")
                    amount = _fmt_amount_short(amt_v, amt_c)
                    parts = [f"**{_cell(tgt)}**"]
                    if dtype:
                        parts.append(_cell(dtype))
                    parts.append(amount)
                    head = " · ".join(parts)
                    src = f" — [источник]({url})" if url else ""
                    lines.append(f"- {head}{src}")
                    sect = _fmt_sectors(sectors)
                    detail = []
                    if sect:
                        detail.append(f"_{_cell(sect, 80)}_")
                    if avail and avail.strip() and avail.strip().lower() != "не указано":
                        detail.append(f"бизнес UZ: {_cell(avail, 120)}")
                    if detail:
                        lines.append(f"  {' · '.join(detail)}")
                    shown += 1
                lines.append("")
                if shown >= CAP:
                    break
            if len(new_deals) > shown:
                lines.append(f"_…и ещё {len(new_deals) - shown}. Полный список — `query.py latest` / `search`._")
            lines.append("</details>")
            lines.append("")

    # --- регуляторика ---
    lines.append(f"## ⚖️ Регуляторика — {len(new_reg)}")
    lines.append("")
    if not new_reg:
        lines.append("_Изменений в регуляторном статусе за период нет._")
    else:
        for r in new_reg:
            etype, title, status, sdate, url = (r[0] or "—").strip(), r[1], r[2], r[3], r[4]
            head = f"- **[{_cell(etype)}]**"
            if title:
                head += f" {_cell(title)}"
            if url:
                head += f" — [источник]({url})"
            lines.append(head)
            sub = []
            if status:
                sub.append(f"статус: {_cell(status)}" + (f" (на {_cell(sdate)})" if sdate else ""))
            elif sdate:
                sub.append(f"дата: {_cell(sdate)}")
            if sub:
                lines.append(f"  _{' · '.join(sub)}_")

    # --- сноска о полноте данных (честно: не все сделки раскрывают сумму) ---
    if new_deals and disclosed < len(new_deals):
        lines.append("")
        lines.append(
            f"> ℹ️ Сумму раскрывают {disclosed} из {len(new_deals)} сделок; "
            f"объёмы — по официально раскрытым данным."
        )

    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="CPR finance radar — 24h digest (container)")
    ap.add_argument("--hours", type=int, default=24)
    ap.add_argument("--db", help="путь к cpr_finance.db (иначе FINANCE_DB или дефолт)")
    args = ap.parse_args()
    print(build_digest(hours=args.hours, db_path=args.db))


if __name__ == "__main__":
    main()

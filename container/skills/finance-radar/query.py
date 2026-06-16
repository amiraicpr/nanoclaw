#!/usr/bin/env python3
"""
CPR amir-finance — read-only аналитика по БД внешнего финансирования.

Чистый stdlib + sqlite3. БД открывается ТОЛЬКО для чтения (mode=ro).
Скрипт НИКОГДА не пишет в БД.

Разрешение пути к БД (в этом порядке):
  1. env FINANCE_DB           (интегратор выставляет в контейнере)
  2. аргумент --db
  3. дефолт — host-путь.

Подкоманды:
  search       — поиск сделок (--lender --sector --deal-type --since --limit)
  latest       — последние сделки (--limit)
  regulatory   — последний статус по каждому event_type (особ. jackson_vanik)
  institutions — профили институтов (МБР/DFI/ЭКА/...)
  compare      — сравнить условия сделок (--sector или --lender)
  stats        — счётчики по lender / deal_type / confidence

Примеры:
  python3 query.py latest --limit 10
  python3 query.py search --lender ЕБРР --sector энергетика --since 2026-01-01
  python3 query.py search --deal-type credit_line --limit 20
  python3 query.py regulatory
  python3 query.py institutions
  python3 query.py compare --sector агро
  python3 query.py compare --lender "Эксимбанк Китая"
  python3 query.py stats
"""
import argparse
import json
import os
import sqlite3
import sys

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


def resolve_db(db_arg=None):
    return os.environ.get("FINANCE_DB") or db_arg or DEFAULT_DB


def connect_ro(db_path):
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def fmt_amount(value, currency):
    if value is None:
        return ""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return ""
    num = f"{int(v):,}".replace(",", " ") if v == int(v) else f"{v:,.2f}".replace(",", " ")
    return f"{num} {(currency or '').strip()}".strip()


def fmt_sectors(sector_tags):
    if not sector_tags:
        return ""
    try:
        arr = json.loads(sector_tags)
        if isinstance(arr, list):
            return ", ".join(str(x) for x in arr if x)
    except Exception:
        pass
    return str(sector_tags)


def fmt_json_array(raw):
    if not raw:
        return ""
    try:
        arr = json.loads(raw)
        if isinstance(arr, list):
            return ", ".join(str(x) for x in arr if x)
    except Exception:
        pass
    return str(raw)


def conf_label(conf):
    return CONFIDENCE_LABEL.get((conf or "").strip(), conf or "—")


def deal_flow(row):
    lender = (row["lender"] or "?").strip()
    target = (row["borrower"] or "").strip()
    interm = (row["intermediary_bank"] or "").strip()
    if target and interm:
        return f"{lender} → {target} (через {interm})"
    if target:
        return f"{lender} → {target}"
    if interm:
        return f"{lender} → (через {interm})"
    return lender


def print_deal(row, indent="  "):
    head = f"{indent}• {deal_flow(row)}"
    if row["deal_type"]:
        head += f" — {row['deal_type']}"
    amount = fmt_amount(row["amount_value"], row["amount_currency"])
    if amount:
        head += f", {amount}"
    print(head)
    sect = fmt_sectors(row["sector_tags"])
    if sect:
        print(f"{indent}    сектор: {sect}")
    if row["channel"]:
        print(f"{indent}    канал: {row['channel']}")
    if row["availability_for_business"]:
        print(f"{indent}    для бизнеса UZ: {row['availability_for_business']}")
    when = row["published_at"] or row["analyzed_at"] or row["collected_at"]
    print(f"{indent}    достоверность: {conf_label(row['confidence'])}"
          + (f" · {when}" if when else ""))
    if row["url"]:
        print(f"{indent}    источник: {row['url']}")


DEAL_COLS = """id, lender, borrower, intermediary_bank, deal_type,
    amount_value, amount_currency, sector_tags, channel,
    availability_for_business, confidence, url, title, summary_ru,
    published_at, analyzed_at, collected_at"""


def cmd_search(con, args):
    where = ["is_finance_deal = 1"]
    params = []
    if args.lender:
        where.append("lender LIKE ?")
        params.append(f"%{args.lender}%")
    if args.deal_type:
        where.append("deal_type = ?")
        params.append(args.deal_type)
    if args.sector:
        where.append("(sector_tags LIKE ? OR availability_for_business LIKE ?)")
        params.extend([f"%{args.sector}%", f"%{args.sector}%"])
    if args.since:
        where.append("COALESCE(published_at, analyzed_at, collected_at) >= ?")
        params.append(args.since)
    sql = (f"SELECT {DEAL_COLS} FROM deals WHERE " + " AND ".join(where)
           + " ORDER BY COALESCE(published_at, analyzed_at, collected_at) DESC LIMIT ?")
    params.append(args.limit)
    rows = con.execute(sql, params).fetchall()
    crit = []
    if args.lender:
        crit.append(f"кредитор~«{args.lender}»")
    if args.sector:
        crit.append(f"сектор~«{args.sector}»")
    if args.deal_type:
        crit.append(f"тип={args.deal_type}")
    if args.since:
        crit.append(f"с {args.since}")
    print(f"🔎 Поиск сделок ({', '.join(crit) or 'все'}) — найдено {len(rows)}")
    print()
    if not rows:
        print("  Ничего не найдено.")
        return
    for r in rows:
        print_deal(r)


def cmd_latest(con, args):
    rows = con.execute(
        f"SELECT {DEAL_COLS} FROM deals WHERE is_finance_deal = 1 "
        "ORDER BY COALESCE(analyzed_at, collected_at) DESC LIMIT ?",
        (args.limit,),
    ).fetchall()
    print(f"🆕 Последние сделки — {len(rows)}")
    print()
    if not rows:
        print("  Сделок нет.")
        return
    for r in rows:
        print_deal(r)


def cmd_regulatory(con, args):
    rows = con.execute(
        """
        SELECT event_type, title, status, status_date, url, confidence,
               summary_ru, collected_at
        FROM regulatory_events
        ORDER BY event_type,
                 COALESCE(status_date, collected_at) DESC
        """
    ).fetchall()
    # последний статус на каждый event_type
    latest = {}
    for r in rows:
        et = r["event_type"] or "—"
        if et not in latest:
            latest[et] = r
    print(f"⚖️ Регуляторный статус — типов событий: {len(latest)}")
    print()
    if not latest:
        print("  Регуляторных событий нет.")
        return
    # jackson_vanik вперёд
    order = sorted(latest.keys(),
                   key=lambda k: (k != "jackson_vanik", k))
    for et in order:
        r = latest[et]
        print(f"• [{et}]" + (f" {r['title']}" if r["title"] else ""))
        if r["status"]:
            line = f"    статус: {r['status']}"
            if r["status_date"]:
                line += f" (на {r['status_date']})"
            print(line)
        elif r["status_date"]:
            print(f"    дата: {r['status_date']}")
        if r["summary_ru"]:
            print(f"    {r['summary_ru']}")
        print(f"    достоверность: {conf_label(r['confidence'])}")
        if r["url"]:
            print(f"    источник: {r['url']}")


def cmd_institutions(con, args):
    rows = con.execute(
        """
        SELECT name, inst_type, country, profile_ru,
               typical_instruments, uz_portfolio_note
        FROM institutions
        ORDER BY inst_type, name
        """
    ).fetchall()
    print(f"🏦 Институты — {len(rows)}")
    print()
    if not rows:
        print("  Профилей нет.")
        return
    for r in rows:
        head = f"• {r['name']}"
        meta = " · ".join(x for x in [r["inst_type"], r["country"]] if x)
        if meta:
            head += f" ({meta})"
        print(head)
        if r["profile_ru"]:
            print(f"    {r['profile_ru']}")
        instr = fmt_json_array(r["typical_instruments"])
        if instr:
            print(f"    инструменты: {instr}")
        if r["uz_portfolio_note"]:
            print(f"    портфель в UZ: {r['uz_portfolio_note']}")


def cmd_compare(con, args):
    if not (args.sector or args.lender):
        print("compare требует --sector или --lender", file=sys.stderr)
        sys.exit(2)
    where = ["is_finance_deal = 1"]
    params = []
    if args.lender:
        where.append("lender LIKE ?")
        params.append(f"%{args.lender}%")
        group_col = "lender"
        title = f"сравнение по кредитору «{args.lender}»"
    if args.sector:
        where.append("(sector_tags LIKE ? OR availability_for_business LIKE ?)")
        params.extend([f"%{args.sector}%", f"%{args.sector}%"])
        group_col = "lender"
        title = f"сравнение по сектору «{args.sector}»"
    sql = (f"SELECT {DEAL_COLS} FROM deals WHERE " + " AND ".join(where)
           + " ORDER BY lender, COALESCE(published_at, analyzed_at, collected_at) DESC")
    rows = con.execute(sql, params).fetchall()
    print(f"⚖️ Сопоставление условий — {title} — сделок {len(rows)}")
    print()
    if not rows:
        print("  Нечего сравнивать.")
        return
    groups = {}
    for r in rows:
        groups.setdefault((r[group_col] or "?").strip(), []).append(r)
    for g, items in groups.items():
        print(f"▸ {g} — {len(items)} сделок")
        for r in items:
            parts = []
            if r["deal_type"]:
                parts.append(r["deal_type"])
            amount = fmt_amount(r["amount_value"], r["amount_currency"])
            if amount:
                parts.append(amount)
            if r["channel"]:
                parts.append(f"канал: {r['channel']}")
            sect = fmt_sectors(r["sector_tags"])
            if sect:
                parts.append(f"сектор: {sect}")
            parts.append(f"дост.: {conf_label(r['confidence'])}")
            target = (r["borrower"] or r["intermediary_bank"] or "").strip()
            lead = f"    – {target + ' · ' if target else ''}" + " | ".join(parts)
            print(lead)
            if r["url"]:
                print(f"        {r['url']}")
        print()


def cmd_stats(con, args):
    total = con.execute(
        "SELECT COUNT(*) FROM deals WHERE is_finance_deal = 1"
    ).fetchone()[0]
    print(f"📈 Статистика — всего финансовых сделок: {total}")
    print()

    def dump(label, sql):
        rows = con.execute(sql).fetchall()
        print(label)
        if not rows:
            print("  (нет данных)")
        for r in rows:
            key = r[0] if r[0] not in (None, "") else "—"
            print(f"  {key}: {r[1]}")
        print()

    dump("По кредитору (топ-15):",
         "SELECT lender, COUNT(*) c FROM deals WHERE is_finance_deal=1 "
         "GROUP BY lender ORDER BY c DESC LIMIT 15")
    dump("По типу сделки:",
         "SELECT deal_type, COUNT(*) c FROM deals WHERE is_finance_deal=1 "
         "GROUP BY deal_type ORDER BY c DESC")
    dump("По достоверности:",
         "SELECT confidence, COUNT(*) c FROM deals WHERE is_finance_deal=1 "
         "GROUP BY confidence ORDER BY confidence")


def main():
    ap = argparse.ArgumentParser(
        description="CPR finance radar — read-only аналитика")
    ap.add_argument("--db", help="путь к cpr_finance.db (иначе FINANCE_DB или дефолт)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("search", help="поиск сделок")
    p.add_argument("--lender")
    p.add_argument("--sector")
    p.add_argument("--deal-type", dest="deal_type")
    p.add_argument("--since", help="дата с (YYYY-MM-DD)")
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("latest", help="последние сделки")
    p.add_argument("--limit", type=int, default=10)
    p.set_defaults(func=cmd_latest)

    p = sub.add_parser("regulatory", help="последний статус по event_type")
    p.set_defaults(func=cmd_regulatory)

    p = sub.add_parser("institutions", help="профили институтов")
    p.set_defaults(func=cmd_institutions)

    p = sub.add_parser("compare", help="сравнить условия сделок")
    p.add_argument("--sector")
    p.add_argument("--lender")
    p.set_defaults(func=cmd_compare)

    p = sub.add_parser("stats", help="счётчики")
    p.set_defaults(func=cmd_stats)

    args = ap.parse_args()
    db_path = resolve_db(args.db)
    try:
        con = connect_ro(db_path)
    except Exception as e:
        print(f"⚠️ Не удалось открыть БД ({db_path}): {e}", file=sys.stderr)
        sys.exit(1)
    try:
        args.func(con, args)
    finally:
        con.close()


if __name__ == "__main__":
    main()

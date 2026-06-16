#!/usr/bin/env python3
"""CLI для CPR Finance Radar — радар внешнего финансирования Узбекистана.

Использование:
    python run.py collect    # init_db + seed (1й раз) + все коллекторы
    python run.py analyze     # AI-категоризация новых deals + regulatory
    python run.py report      # дайджест
    python run.py pipeline    # collect → analyze
"""
import argparse
import logging
import os
import sys
from pathlib import Path

import yaml

# Корень проекта в sys.path, чтобы 'src' импортировался при запуске отсюда.
PROJECT_DIR = Path(__file__).parent
sys.path.insert(0, str(PROJECT_DIR))

# Загружаем переменные окружения из dotenv-файлов. Порядок: сначала локальный
# .env проекта, затем общий секрет-файл ~/.cpr-secrets/congress.env (если есть),
# чтобы CONGRESS_API_KEY был доступен и из CLI, и из launchd-джобов. setdefault:
# уже выставленные в окружении значения не перезатираются.
def _load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().strip().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            # Снимаем возможные кавычки вокруг значения.
            value = value.strip().strip('"').strip("'")
            os.environ.setdefault(key.strip(), value)


_load_env_file(PROJECT_DIR / ".env")
_load_env_file(Path.home() / ".cpr-secrets" / "congress.env")

CONFIG_PATH = PROJECT_DIR / "config.yaml"

from src.storage.database import (
    init_db, seed_institutions, seed_sources,
    get_unanalyzed_deals, get_unanalyzed_regulatory,
    normalize_existing_lenders, normalize_existing_amounts, backfill_amount_units,
    get_deals_missing_amount, set_deal_amount,
    seed_programs, get_programs, upsert_program,
)
from src.collectors.institutional import collect_institutional
from src.collectors.regulatory import collect_regulatory
from src.collectors.rss import collect_rss


def setup_logging(verbose: bool = False):
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        return {}
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _print_collected(label: str, items: list):
    print(f"\n{label}: {len(items)}")
    for d in items[:15]:
        print(f"  • {d['source_name']}: {(d.get('title') or '')[:70]}")
    if len(items) > 15:
        print(f"  ... и ещё {len(items) - 15}")


def cmd_collect(args):
    cfg = load_config()
    init_db()
    # Первый запуск: засеваем справочники институтов и таблицу sources
    # (seed_sources читает встроенный SEED_SOURCES — оба идемпотентны).
    seed_institutions()
    seed_sources()

    institutional = cfg.get("institutional_sources", []) or []
    regulatory = cfg.get("regulatory_sources", []) or []
    rss = cfg.get("rss_sources", []) or []

    new_deals = collect_institutional(institutional)
    new_rss = collect_rss(rss) if rss else []
    new_reg = collect_regulatory(regulatory)

    _print_collected("Новых deals (институциональные)", new_deals)
    if rss:
        _print_collected("Новых deals (RSS)", new_rss)
    _print_collected("Новых регуляторных событий", new_reg)
    return {"deals": new_deals + new_rss, "regulatory": new_reg}


def cmd_analyze(args):
    init_db()
    from src.analysis.categorize import analyze_new_deals, analyze_new_regulatory
    deals = analyze_new_deals()
    reg = analyze_new_regulatory()
    print(f"\nПроанализировано deals: {len(deals)}")
    print(f"Проанализировано регуляторных событий: {len(reg)}")


def cmd_report(args):
    init_db()
    from src.report.digest import build_digest
    print(build_digest())


def cmd_normalize(args):
    """Одноразовый бэкфилл канонизации кредиторов по существующим строкам."""
    init_db()
    changed = normalize_existing_lenders()
    print(
        f"Канонизация существующих строк: "
        f"lender изменено {changed['lender']}, "
        f"intermediary_bank изменено {changed['intermediary_bank']}"
    )


def cmd_normalize_amounts(args):
    """Бэкфилл сумм: чинит исторические суммы World Bank (млн→абсолютные USD)."""
    init_db()
    res = normalize_existing_amounts()
    print(f"WB-формат: исправлено {res['fixed']} из {res['scanned']} строк с «Total commitment».")
    units = backfill_amount_units()
    print(f"Единицы (млн/млрд): исправлено {units['fixed']} из {units['scanned']} сделок с суммой < 1e6.")


def cmd_enrich_amounts(args):
    """Обогащает суммы с detail-страниц источников (AIIB/EBRD прямо, ADB — Apify).

    Берёт сделки с пустой суммой и detail-URL, тянет страницу, извлекает сумму
    детерминированно, проставляет в БД. --source ограничивает один источник;
    --limit — потолок сделок на источник (бережём compute units Apify)."""
    init_db()
    from src.collectors.enrich import enrich_amounts
    sources = [args.source] if args.source else ["AIIB", "EBRD", "ADB"]
    total = 0
    for src in sources:
        rows = get_deals_missing_amount(src, limit=args.limit)
        if not rows:
            print(f"{src}: нет сделок без суммы с detail-URL.")
            continue
        print(f"{src}: обогащаю {len(rows)} сделок…")
        found = enrich_amounts(rows, src)
        for deal_id, amount, currency in found:
            set_deal_amount(deal_id, amount, currency)
        total += len(found)
        print(f"{src}: проставлено сумм — {len(found)}/{len(rows)}.")
    print(f"Итого обогащено: {total}.")


_COLLATERAL_LABEL = {
    "no": "❌ не нужен", "partial": "🟡 частично", "guarantee_substitutes": "🟡 гарантия",
    "yes": "✅ нужен", "unknown": "— уточнить",
}
_FEAS_LABEL = {"no": "не нужно", "simplified": "упрощённое", "yes": "нужно", "unknown": "уточнить"}


def cmd_programs(args):
    """Каталог ВОЗМОЖНОСТЕЙ финансирования (консалтинг): под профиль клиента —
    что доступно, где подать, нужен ли залог/ТЭО. Markdown → можно слать в Telegram."""
    init_db()
    seed_programs()  # идемпотентный MVP-сид
    progs = get_programs(segment=args.segment, no_collateral=args.no_collateral,
                         no_feasibility=args.no_feasibility)
    seg = args.segment or "все сегменты"
    flt = []
    if args.no_collateral:
        flt.append("без залога")
    if args.no_feasibility:
        flt.append("без/упрощ. ТЭО")
    flt_s = f" · фильтр: {', '.join(flt)}" if flt else ""

    out = [f"# 🏦 Финансирование для предпринимателей УЗ — что доступно",
           f"**Сегмент:** {seg}{flt_s} · **программ:** {len(progs)}", ""]
    if not progs:
        out.append("_Под заданные условия программ не найдено._")
        print("\n".join(out)); return
    out += ["> ⚠️ Лиды для консалтинга. Условия финально сверяются в банке (страницы продуктов меняются).", "",
            "| Программа | Где подать | Залог | ТЭО | Условия |",
            "|:--|:--|:--|:--|:--|"]
    for p in progs:
        cond = " · ".join(x for x in (p.get("rate_note"), p.get("tenor_note")) if x) or "—"
        out.append(
            f"| {p['title']} | {p.get('apply_via') or '—'} "
            f"| {_COLLATERAL_LABEL.get(p.get('collateral_required'), '— уточнить')} "
            f"| {_FEAS_LABEL.get(p.get('feasibility_study_required'), 'уточнить')} | {cond} |"
        )
    out.append("")
    out.append("<details><summary>📋 Подробнее по каждой программе</summary>")
    out.append("")
    for p in progs:
        out.append(f"**{p['title']}** — _{p.get('provider') or ''}_")
        if p.get("summary_ru"):
            out.append(p["summary_ru"])
        if p.get("collateral_note"):
            out.append(f"• Залог: {p['collateral_note']}")
        if p.get("eligibility"):
            out.append(f"• Кому: {p['eligibility']}")
        if p.get("how_to_apply"):
            out.append(f"• Как подать: {p['how_to_apply']}")
        if p.get("source_url"):
            out.append(f"• Источник: {p['source_url']}")
        out.append("")
    out.append("</details>")
    print("\n".join(out))


def cmd_crawl_programs(args):
    """Краулит продуктовые страницы банков → AI-извлечение полей → таблица programs.
    Наполняет каталог возможностей реальными продуктами. Идемпотентно (upsert по
    provider+apply_via+title). --bank — один банк; --limit — продуктов на банк."""
    init_db()
    from src.collectors.programs import crawl_programs
    from src.analysis.categorize import analyze_program, _make_client
    cands = crawl_programs(bank=args.bank, limit=args.limit)
    if not cands:
        print("Кандидатов не найдено (листинг недоступен или нет продуктовых ссылок).")
        return
    client, backend, _workers = _make_client()
    if client is None:
        print(f"AI-backend '{backend}' недоступен — извлечение невозможно.")
        return
    print(f"Кандидатов: {len(cands)}. Извлекаю поля (backend={backend})…")
    model = args.model or "claude-haiku-4-5"
    saved = 0
    for c in cands:
        res = analyze_program(c, client, model=model)
        if not res or not res.get("is_program"):
            continue
        upsert_program({
            "title": res.get("title") or c.get("title") or "—",
            "provider": res.get("provider") or c["source_name"],
            "apply_via": c["source_name"],            # где подать = банк (детерминированно)
            "apply_channel_type": "bank",
            "target_segment": res.get("target_segment") or [],
            "instrument": res.get("instrument"),
            "collateral_required": res.get("collateral_required") or "unknown",
            "collateral_note": res.get("collateral_note"),
            "feasibility_study_required": res.get("feasibility_study_required") or "unknown",
            "amount_min": res.get("amount_min"), "amount_max": res.get("amount_max"),
            "amount_currency": res.get("amount_currency"),
            "rate_note": res.get("rate_note"), "tenor_note": res.get("tenor_note"),
            "eligibility": res.get("eligibility"), "how_to_apply": res.get("how_to_apply"),
            "summary_ru": res.get("summary_ru"), "source_url": c["url"],
            "confidence": res.get("confidence") or "A",
            "evidence_snippet": res.get("evidence_snippet"), "status": "unverified",
        })
        saved += 1
        print(f"  ✓ {res.get('title','?')[:50]} [{res.get('collateral_required','?')}/залог]")
    print(f"Сохранено программ: {saved}/{len(cands)}.")


def cmd_pipeline(args):
    cmd_collect(args)
    cmd_analyze(args)
    # Обогащаем суммы с detail-страниц (новые сделки без суммы). Идемпотентно:
    # трогает только записи с NULL amount и detail-URL.
    args.source = None
    args.limit = 100
    cmd_enrich_amounts(args)


def main():
    parser = argparse.ArgumentParser(description="CPR Finance Radar")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("collect", help="Собрать все источники (институциональные + регуляторные + RSS)")
    sub.add_parser("analyze", help="AI-категоризация новых записей")
    sub.add_parser("report", help="Дайджест")
    sub.add_parser("normalize", help="Одноразовый бэкфилл канонизации кредиторов по существующим строкам")
    sub.add_parser("normalize-amounts", help="Бэкфилл сумм World Bank (млн USD → абсолютные)")
    p_enrich = sub.add_parser("enrich-amounts", help="Обогащение сумм с detail-страниц (AIIB/EBRD прямо, ADB — Apify)")
    p_enrich.add_argument("--source", choices=["AIIB", "EBRD", "ADB"], help="только один источник")
    p_enrich.add_argument("--limit", type=int, default=100, help="потолок сделок на источник")
    p_prog = sub.add_parser("programs", help="Каталог возможностей финансирования (консалтинг): что доступно клиенту")
    p_prog.add_argument("--segment", help="agri|dehkan|women|msme|exporter|startup|green|trade|rural")
    p_prog.add_argument("--no-collateral", action="store_true", help="только без залога / с гарантией-заменителем")
    p_prog.add_argument("--no-feasibility", action="store_true", help="только без ТЭО / упрощённое")
    p_crawl = sub.add_parser("crawl-programs", help="Краул продуктовых страниц банков → AI → таблица programs")
    p_crawl.add_argument("--bank", help="один банк (Hamkorbank|Ipak Yuli Bank|SQB|Davr Bank|Agrobank)")
    p_crawl.add_argument("--limit", type=int, default=12, help="продуктов на банк")
    p_crawl.add_argument("--model", help="модель для извлечения (по умолч. claude-haiku-4-5)")
    sub.add_parser("pipeline", help="Полный цикл: collect → analyze")

    args = parser.parse_args()
    setup_logging(args.verbose)

    commands = {
        "collect": cmd_collect,
        "analyze": cmd_analyze,
        "report": cmd_report,
        "normalize": cmd_normalize,
        "normalize-amounts": cmd_normalize_amounts,
        "enrich-amounts": cmd_enrich_amounts,
        "programs": cmd_programs,
        "crawl-programs": cmd_crawl_programs,
        "pipeline": cmd_pipeline,
    }
    commands[args.command](args)


if __name__ == "__main__":
    main()

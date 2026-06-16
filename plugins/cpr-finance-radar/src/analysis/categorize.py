"""AI-категоризация финансовых сигналов: сделки внешнего финансирования и
регуляторные события (Jackson-Vanik, OECD-категория, санкции, ECA).

Модель той же формы, что и media-analytics/sentiment.py:
backend-выбор через ANALYSIS_BACKEND, claude-haiku-4-5, temperature=0,
assistant-prefill "{", lenient JSON-парсинг, ThreadPoolExecutor с
ANALYSIS_CONCURRENCY и cap ANALYSIS_MAX_PER_RUN, update-back паттерн.
"""
import logging
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from anthropic import Anthropic

from src.analysis._json_utils import parse_json_lenient
from src.analysis.claude_cli_client import ClaudeCliClient
from src.storage.database import (
    canonicalize_lender,
    fix_amount_units,
    get_unanalyzed_deals,
    get_unanalyzed_regulatory,
    update_deal_analysis,
    update_regulatory_analysis,
)

logger = logging.getLogger(__name__)

# LENDER CANONICALIZATION живёт в storage/database.py как ЕДИНАЯ точка
# нормализации внутри update_deal_analysis() — поле нормализуется ВСЕГДА,
# независимо от вывода модели. Здесь импортируем тот же canonicalize_lender,
# чтобы (belt-and-suspenders) нормализовать заранее в analyze_deal() и не
# держать вторую копию карты алиасов (избегаем дрейфа). Промпт ниже отдельно
# просит модель сразу выводить короткое каноническое имя.

# Правила корректности встраиваются ДОСЛОВНО в оба промпта. Ложный
# финансовый сигнал опаснее медийного, поэтому планка выше.
CORRECTNESS_RULES = """CORRECTNESS RULES (financial-grade; a false-positive finance signal is MORE dangerous than a media one):
- Extract ONLY facts present in the source text. Never infer, never forecast, never treat a statement/announcement as an accomplished fact.
- evidence_snippet is MANDATORY for every extracted record — a verbatim quote from the text that supports the extraction. If you cannot quote it, do not assert it.
- amount_value / amount_currency: fill ONLY when an explicit concrete number is in the text. Otherwise NULL.
- "without collateral" / "no TEO/business-plan" claims: only when explicitly stated.
- Status tracking carries a date and a confidence tier, never a prediction.
- Source confidence tiers: A = official institutional disclosure (IFC/ADB/EBRD/WB/congress.gov/OECD), B = business media, C = Telegram/secondary.
- temperature=0, deterministic. When unsure, set is_finance_deal=false or confidence="C" and say so in summary_ru ("требует уточнения")."""


DEAL_PROMPT = """Ты — финансовый аналитик радара внешнего финансирования для Узбекистана. Определи, является ли публикация сделкой внешнего финансирования, релевантной Узбекистану, и извлеки структурированные метаданные.

Верни ТОЛЬКО JSON (без markdown, без пояснений):
{{
  "is_finance_deal": <true|false — true только если это сделка/инструмент внешнего финансирования, релевантный Узбекистану>,
  "deal_type": "<loan|credit_line|syndication|eurobond|guarantee|grant|equity|framework или null>",
  "lender": "<кредитор/донор/инвестор или null>",
  "borrower": "<заёмщик/получатель или null>",
  "intermediary_bank": "<банк-посредник/агент или null>",
  "amount_value": <число или null — ТОЛЬКО если конкретная сумма явно указана в тексте>,
  "amount_currency": "<\\"USD\\"|\\"EUR\\"|\\"UZS\\" и т.п. или null>",
  "sector_tags": ["сектор1", "сектор2"],
  "channel": "<канал/программа/инструмент финансирования или null>",
  "availability_for_business": "<короткая фраза на русском о доступности для бизнеса — ТОЛЬКО из текста>",
  "summary_ru": "<1-2 предложения на русском>",
  "confidence": "<A|B|C>",
  "evidence_snippet": "<дословная цитата из текста-источника — ОБЯЗАТЕЛЬНО, никогда не пусто>"
}}

{rules}

Дополнительно:
- lender / intermediary_bank — если кредитор/донор/банк-посредник является одним из институтов EBRD, IFC, ADB, AIIB, JICA, World Bank, US EXIM, US DFC, IsDB, KfW, OECD, выводи РОВНО его короткое каноническое имя из этого списка (например «Asian Infrastructure Investment Bank» → AIIB, «Export-Import Bank of the United States»/«EXIM» → US EXIM), а не полное название, не вариант в скобках и не дубль.
- deal_type — ровно одно из: loan, credit_line, syndication, eurobond, guarantee, grant, equity, framework — либо null, если тип не определяется из текста.
- sector_tags — массив строк; пустой массив, если секторы не указаны.
- availability_for_business — описывай только то, что явно сказано в тексте о доступности средств для бизнеса; иначе короткое "не указано".
- confidence — тир источника: A = официальное институциональное раскрытие (IFC/ADB/EBRD/WB/congress.gov/OECD), B = деловые СМИ, C = Telegram/вторичный.
- evidence_snippet ОБЯЗАТЕЛЕН и не может быть пустым. Если ты не можешь привести дословную цитату, подтверждающую сделку, ставь is_finance_deal=false.
- ВАЖНО: внутри текстовых полей JSON НЕ используй двойные кавычки ("). Используй «ёлочки» или одинарные '. Иначе JSON сломается.

[{source}] {title}
{content}"""


REG_PROMPT = """Ты — финансовый аналитик радара внешнего финансирования для Узбекистана. Определи регуляторное/правовое событие, влияющее на доступ Узбекистана к внешнему финансированию, и извлеки структурированные метаданные.

Верни ТОЛЬКО JSON (без markdown, без пояснений):
{{
  "event_type": "<jackson_vanik|oecd_category|sanctions|eca|other>",
  "summary_ru": "<1-2 предложения на русском>",
  "status": "<текущий статус строкой — ТОЛЬКО из текста>",
  "status_date": "<ISO-дата (YYYY-MM-DD) или null>",
  "confidence": "<A|B|C>",
  "evidence_snippet": "<дословная цитата из текста-источника — ОБЯЗАТЕЛЬНО, никогда не пусто>"
}}

{rules}

Дополнительно:
- event_type — ровно одно из: jackson_vanik, oecd_category, sanctions, eca, other.
- status — текущий статус только из текста; не прогнозируй и не достраивай.
- status_date — ISO-дата, если она явно есть в тексте; иначе null.
- confidence — тир источника: A = официальное институциональное раскрытие (IFC/ADB/EBRD/WB/congress.gov/OECD), B = деловые СМИ, C = Telegram/вторичный.
- evidence_snippet ОБЯЗАТЕЛЕН и не может быть пустым. Если ты не можешь привести дословную цитату, ставь confidence="C".
- ВАЖНО: внутри текстовых полей JSON НЕ используй двойные кавычки ("). Используй «ёлочки» или одинарные '. Иначе JSON сломается.

[{source}] {title}
{content}"""


def _analyze_one(item: dict, client, model: str, prompt_tmpl: str) -> dict | None:
    title = item.get("title", "")
    content = item.get("content", "")
    if not title and not content:
        return None

    if len(content) > 2000:
        content = content[:2000] + "..."

    prompt = prompt_tmpl.format(
        rules=CORRECTNESS_RULES,
        source=item.get("source_name", ""),
        title=title,
        content=content,
    )

    for attempt in range(2):
        try:
            response = client.messages.create(
                model=model,
                max_tokens=1200,
                temperature=0,
                messages=[
                    {"role": "user", "content": prompt},
                    {"role": "assistant", "content": "{"},
                ],
            )
            text = "{" + response.content[0].text
            truncated = response.stop_reason == "max_tokens"

            parsed = parse_json_lenient(text, truncated=truncated)
            if parsed is not None:
                return parsed

            if attempt == 0:
                logger.warning(
                    f"JSON retry для записи {item.get('id')} (stop={response.stop_reason})"
                )
                continue
            logger.error(
                f"JSON ошибка для записи {item.get('id')} (stop={response.stop_reason})"
            )
            return None
        except Exception as e:
            logger.error(f"API ошибка для записи {item.get('id')}: {type(e).__name__}: {e}")
            return None


def analyze_deal(deal: dict, client, model: str) -> dict | None:
    """Категоризирует одну сделку. evidence_snippet обязателен — если модель
    не смогла привести цитату, считаем это НЕ финансовой сделкой."""
    result = _analyze_one(deal, client, model, DEAL_PROMPT)
    if result is None:
        return None
    # Канонизация кредитора/банка-посредника ДО записи: одну организацию
    # модель может назвать по-разному — сводим к короткому канону.
    if result.get("lender") is not None:
        result["lender"] = canonicalize_lender(result["lender"])
    if result.get("intermediary_bank") is not None:
        result["intermediary_bank"] = canonicalize_lender(result["intermediary_bank"])
    # C1-фикс: AI теряет множитель («USD670 million» → 670). Восстанавливаем
    # детерминированно из текста-источника ДО записи.
    if result.get("amount_value") is not None:
        result["amount_value"] = fix_amount_units(result["amount_value"], deal.get("content", ""))
    snippet = result.get("evidence_snippet")
    if not (isinstance(snippet, str) and snippet.strip()):
        # Без дословного подтверждения сделка не утверждается.
        result["is_finance_deal"] = False
        result["evidence_snippet"] = ""
    return result


def analyze_regulatory(reg: dict, client, model: str) -> dict | None:
    """Категоризирует одно регуляторное событие. evidence_snippet обязателен —
    если модель не смогла привести цитату, понижаем confidence до "C"."""
    result = _analyze_one(reg, client, model, REG_PROMPT)
    if result is None:
        return None
    snippet = result.get("evidence_snippet")
    if not (isinstance(snippet, str) and snippet.strip()):
        result["confidence"] = "C"
        result["evidence_snippet"] = ""
    return result


PROGRAM_PROMPT = """Ты — финансовый консультант. Перед тобой ТЕКСТ СТРАНИЦЫ кредитного продукта банка Узбекистана. Извлеки параметры программы финансирования, под которую ПРЕДПРИНИМАТЕЛЬ/ФЕРМЕР может подать заявку. Это для консалтинга — точность условий критична.

Верни ТОЛЬКО JSON (без markdown):
{{
  "is_program": <true|false — true только если это конкретный кредитный/лизинговый/гарантийный ПРОДУКТ для бизнеса, а не новость/общая страница>,
  "title": "<название продукта>",
  "provider": "<источник средств: если в тексте явно линия EBRD/IFC/ADB/AIIB/World Bank/IFAD/госфонда — выведи его; иначе сам банк>",
  "instrument": "<loan|credit_line|guarantee|grant|leasing|micro|overdraft|factoring или null>",
  "target_segment": [<подмножество: "agri","dehkan","women","msme","startup","exporter","green","trade","youth","micro"; [] если не указано>],
  "collateral_required": "<no|partial|guarantee_substitutes|yes|unknown — no/partial/guarantee_substitutes ТОЛЬКО при дословном указании в тексте, иначе unknown>",
  "collateral_note": "<кратко про обеспечение из текста или null>",
  "feasibility_study_required": "<no|simplified|yes|unknown — no/simplified ТОЛЬКО при явном указании, иначе unknown>",
  "amount_min": <число или null>,
  "amount_max": <число или null>,
  "amount_currency": "<UZS|USD|EUR или null>",
  "rate_note": "<ставка строкой из текста или null>",
  "tenor_note": "<срок/льготный период строкой или null>",
  "eligibility": "<кому доступно — кратко из текста или null>",
  "how_to_apply": "<как подать — кратко или null>",
  "summary_ru": "<1-2 предложения>",
  "confidence": "A",
  "evidence_snippet": "<дословная цитата из текста про условия — ОБЯЗАТЕЛЬНО>"
}}

{rules}

Дополнительно:
- Это ПРОДУКТОВАЯ страница банка → confidence="A" (первоисточник условий).
- collateral_required и feasibility_study_required: значения no/partial/simplified СТАВЬ ТОЛЬКО если в тексте явно сказано (напр. «без залога», «залог не требуется», «без бизнес-плана», «упрощённое ТЭО»). Нет явного указания → "unknown". Ложное «без залога» опаснее пропуска.
- amount_* — только явные числа из текста; единицы (млн/тыс.) приводи к абсолютному числу.
- target_segment — только сегменты, явно следующие из текста.
- evidence_snippet ОБЯЗАТЕЛЕН. Не можешь процитировать условия — ставь is_program=false.
- Внутри строк JSON НЕ используй двойные кавычки (") — только «ёлочки» или '.

[{source}] {title}
{content}"""


def analyze_program(item: dict, client, model: str) -> dict | None:
    """Извлекает параметры программы финансирования со страницы продукта банка.
    Контент длиннее, чем у сделок (условия бывают глубоко на странице) — режем
    по 4000. evidence_snippet обязателен, иначе is_program=false."""
    content = item.get("content", "")
    if not content.strip():
        return None
    if len(content) > 4000:
        content = content[:4000] + "..."
    prompt = PROGRAM_PROMPT.format(
        rules=CORRECTNESS_RULES, source=item.get("source_name", ""),
        title=item.get("title", ""), content=content,
    )
    for attempt in range(2):
        try:
            response = client.messages.create(
                model=model, max_tokens=1400, temperature=0,
                messages=[{"role": "user", "content": prompt},
                          {"role": "assistant", "content": "{"}],
            )
            text = "{" + response.content[0].text
            parsed = parse_json_lenient(text, truncated=response.stop_reason == "max_tokens")
            if parsed is not None:
                snippet = parsed.get("evidence_snippet")
                if not (isinstance(snippet, str) and snippet.strip()):
                    parsed["is_program"] = False
                return parsed
            if attempt == 0:
                continue
            return None
        except Exception as e:  # noqa: BLE001
            logger.error(f"program API ошибка ({item.get('url')}): {type(e).__name__}: {e}")
            return None


def _make_client():
    """Создаёт клиент по ANALYSIS_BACKEND (как в sentiment.py). Возвращает
    (client, backend, workers) или (None, backend, workers) при ошибке."""
    backend = os.environ.get("ANALYSIS_BACKEND", "claude_cli").strip().lower()
    # Concurrency depends on the backend: `claude -p` spawns one subprocess
    # per call so 4 parallel calls are comfortable; the direct SDK can go
    # higher but we keep both modest to stay below Anthropic's tier limits.
    default_concurrency = "4" if backend == "claude_cli" else "8"
    workers = int(os.environ.get("ANALYSIS_CONCURRENCY", default_concurrency))
    try:
        if backend == "anthropic_api":
            client = Anthropic(auth_token="placeholder")
        else:
            client = ClaudeCliClient()
    except Exception as e:
        logger.error(f"Не удалось создать клиент ({backend}): {e}")
        return None, backend, workers
    return client, backend, workers


def _cap_batch(items: list[dict], kind: str) -> list[dict]:
    """Cap per-run batch — a cron must not consume an entire 5-hour
    subscription window or block the next tick. Backlog drains naturally
    across multiple runs. Set to 0 (or unset and bigger than backlog) to
    disable the cap."""
    max_per_run = int(os.environ.get("ANALYSIS_MAX_PER_RUN", "0"))
    if max_per_run > 0 and len(items) > max_per_run:
        logger.info(
            f"Backlog {kind} {len(items)} > ANALYSIS_MAX_PER_RUN={max_per_run}; "
            f"processing oldest {max_per_run} this run"
        )
        # get_unanalyzed_* возвращают oldest-first; режем голову очереди.
        items = items[:max_per_run]
    return items


def analyze_new_deals(model: str = "claude-haiku-4-5"):
    """Категоризирует все сделки без анализа.

    Backend selected by `ANALYSIS_BACKEND` env var:
      - `claude_cli` (default) — shells out to `claude -p`, reusing the
        Mac's Claude Code subscription. No API key required. Subject to
        the subscription's 5-hour rate limits.
      - `anthropic_api` — direct Anthropic SDK. Requires a working
        ANTHROPIC_API_KEY (or OneCLI proxy with a populated vault entry).
    """
    deals = get_unanalyzed_deals()
    if not deals:
        logger.info("Нет сделок для анализа")
        return []

    deals = _cap_batch(deals, "deals")

    client, backend, workers = _make_client()
    if client is None:
        return []

    logger.info(
        f"Категоризация {len(deals)} сделок моделью {model} "
        f"(backend={backend}, workers={workers})"
    )

    results = []

    def _process(deal: dict) -> tuple[dict, dict | None]:
        try:
            return deal, analyze_deal(deal, client, model)
        except Exception as e:
            logger.error(f"Поток упал для сделки {deal.get('id')}: {e}")
            return deal, None

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = [ex.submit(_process, d) for d in deals]
        for fut in as_completed(futures):
            deal, result = fut.result()
            if not result:
                continue

            update_deal_analysis(deal["id"], result)
            deal.update(result)
            results.append(deal)

            flags = []
            if result.get("is_finance_deal"):
                flags.append("FIN")
            if result.get("deal_type"):
                flags.append(result["deal_type"])
            if result.get("amount_value") and result.get("amount_currency"):
                flags.append(f"{result['amount_value']}{result['amount_currency']}")
            if result.get("confidence"):
                flags.append(result["confidence"])

            flag_str = f" [{' | '.join(flags)}]" if flags else ""
            logger.info(
                f"  {flag_str} {(deal.get('title') or '')[:50]}"
            )

    logger.info(f"Категоризировано сделок: {len(results)} из {len(deals)}")
    return results


def analyze_new_regulatory(model: str = "claude-haiku-4-5"):
    """Категоризирует все регуляторные события без анализа.

    Backend selected by `ANALYSIS_BACKEND` env var (см. analyze_new_deals).
    """
    regs = get_unanalyzed_regulatory()
    if not regs:
        logger.info("Нет регуляторных событий для анализа")
        return []

    regs = _cap_batch(regs, "regulatory")

    client, backend, workers = _make_client()
    if client is None:
        return []

    logger.info(
        f"Категоризация {len(regs)} регуляторных событий моделью {model} "
        f"(backend={backend}, workers={workers})"
    )

    results = []

    def _process(reg: dict) -> tuple[dict, dict | None]:
        try:
            return reg, analyze_regulatory(reg, client, model)
        except Exception as e:
            logger.error(f"Поток упал для события {reg.get('id')}: {e}")
            return reg, None

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = [ex.submit(_process, r) for r in regs]
        for fut in as_completed(futures):
            reg, result = fut.result()
            if not result:
                continue

            update_regulatory_analysis(reg["id"], result)
            reg.update(result)
            results.append(reg)

            flags = []
            if result.get("event_type"):
                flags.append(result["event_type"])
            if result.get("status"):
                flags.append(str(result["status"])[:20])
            if result.get("confidence"):
                flags.append(result["confidence"])

            flag_str = f" [{' | '.join(flags)}]" if flags else ""
            logger.info(
                f"  {flag_str} {(reg.get('title') or '')[:50]}"
            )

    logger.info(f"Категоризировано событий: {len(results)} из {len(regs)}")
    return results

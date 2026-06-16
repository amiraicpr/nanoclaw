"""Перевод структуры отчёта RU → грамотный литературный узбекский (латиница).

Принцип: переводим НЕ HTML, а сам data-словарь (до рендера). Так перевод
получает чистый текст без разметки, а статические подписи интерфейса берутся
из i18n-словаря шаблона (LABELS), поэтому их переводить не нужно.

Переводятся ВСЕ свободные тексты, включая САМИ ПОСТЫ (заголовки + summary) и
комментарии — отчёт у нас, как у конкурента, включает публикации, и узбекский
читатель должен видеть их на узбекском.

Что НЕ трогаем: числа, URL, org/домены примеров, sentiment_label, issue_type,
эмодзи, температурный bar.

Реализация: рекурсивно собираем (path → text) по белому списку ключей,
батчим в claude_cli одним JSON-запросом, возвращаем глубокую копию словаря
с заменёнными строками. При ошибке/недоступности AI — возвращаем исходный RU
(UZ-файл тогда честно помечается баннером в деливери-слое).
"""
import copy
import json
import logging

from src.analysis.claude_cli_client import ClaudeCliClient

logger = logging.getLogger(__name__)

# Ключи словаря, ЗНАЧЕНИЯ которых (строки) подлежат переводу.
_STR_KEYS = {
    "title", "summary", "content", "context_sample", "text", "label",
    "level", "period_label", "window_label", "effect", "reliability",
    "deadline", "kpi", "org",
}
# Ключи, значения которых — СПИСОК строк (каждую переводим).
_LIST_STR_KEYS = {"executive_summary"}

TRANSLATE_PROMPT = """Ты — профессиональный переводчик на ГРАМОТНЫЙ ЛИТЕРАТУРНЫЙ
УЗБЕКСКИЙ ЯЗЫК (ЛАТИНИЦА, современная орфография O‘zbekiston). Переведи значения
из JSON ниже с русского на узбекский. Правила:
- сохраняй смысл, официально-деловой стиль муниципальной аналитики;
- имена собственные, топонимы и названия организаций передавай корректно на
  узбекской латинице (напр. «хокимият» → «hokimlik», «Чиланзар» → «Chilonzor»);
- НЕ переводи и не меняй ключи; переводи только значения;
- НЕ добавляй пояснений, кавычек-ёлочек, markdown;
- если значение — число, URL или латинская аббревиатура, верни как есть.

JSON для перевода:
{payload}

Верни СТРОГО JSON-объект с теми же ключами и переведёнными значениями."""


def _collect(node, path, acc):
    if isinstance(node, dict):
        for k, v in node.items():
            p = f"{path}.{k}" if path else k
            if k in _STR_KEYS and isinstance(v, str) and v.strip():
                acc[p] = v
            elif k in _LIST_STR_KEYS and isinstance(v, list):
                for i, item in enumerate(v):
                    if isinstance(item, str) and item.strip():
                        acc[f"{p}[{i}]"] = item
            else:
                _collect(v, p, acc)
    elif isinstance(node, list):
        for i, item in enumerate(node):
            _collect(item, f"{path}[{i}]", acc)


def _apply(node, path, tr):
    if isinstance(node, dict):
        for k, v in list(node.items()):
            p = f"{path}.{k}" if path else k
            if k in _STR_KEYS and isinstance(v, str) and p in tr:
                node[k] = tr[p]
            elif k in _LIST_STR_KEYS and isinstance(v, list):
                node[k] = [tr.get(f"{p}[{i}]", x) for i, x in enumerate(v)]
            else:
                _apply(v, p, tr)
    elif isinstance(node, list):
        for i, item in enumerate(node):
            _apply(item, f"{path}[{i}]", tr)


def _chunks(d: dict, size: int):
    items = list(d.items())
    for i in range(0, len(items), size):
        yield dict(items[i:i + size])


def translate_report(data: dict, model: str = "claude-haiku-4-5",
                     batch_size: int = 60) -> tuple[dict, bool]:
    """RU data-словарь → UZ (латиница). Возвращает (translated_copy, ok).

    ok=False означает, что перевод не удался и вернулся исходный RU —
    деливери-слой обязан показать баннер «перевод недоступен».
    """
    out = copy.deepcopy(data)
    flat: dict[str, str] = {}
    _collect(out, "", flat)
    if not flat:
        return out, False

    client = ClaudeCliClient(timeout_sec=180)
    translated: dict[str, str] = {}
    ok = True
    for chunk in _chunks(flat, batch_size):
        prompt = TRANSLATE_PROMPT.format(payload=json.dumps(chunk, ensure_ascii=False))
        try:
            resp = client.messages.create(
                model=model, max_tokens=8000, temperature=0,
                messages=[{"role": "user", "content": prompt}],
            )
            part = json.loads(resp.content[0].text)
            translated.update({k: str(v) for k, v in part.items()})
        except Exception as e:
            logger.warning(f"translate_report: батч не переведён ({e})")
            ok = False

    if translated:
        _apply(out, "", translated)
    # помечаем язык
    out.setdefault("meta", {})["lang"] = "uz"
    return out, ok and bool(translated)

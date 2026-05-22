"""Общий парсер JSON-ответов от LLM с восстановлением.

Используется в sentiment.py и comments_analysis.py.
"""
import json
import re


def parse_json_lenient(
    text: str,
    truncated: bool = False,
    array_key: str | None = None,
    tail: str = "",
) -> dict | None:
    """Парсит JSON-ответ от LLM с несколькими попытками восстановления.

    Стратегия:
        1) Снять ```-обёртку, убрать trailing commas и control chars.
        2) json.loads напрямую.
        3) Заменить «висячие» прямые кавычки внутри строковых значений на ёлочки.
           (Haiku часто пишет `"Буюк "ипак" йули"`, что ломает парсер.)
        4) Если ответ обрезан или есть `array_key` — обрезать массив по последнему
           полному объекту и дописать `tail` для закрытия структуры.

    Args:
        text: сырой ответ LLM (уже с префилл-`{`, если он был).
        truncated: True если stop_reason == "max_tokens".
        array_key: имя массива, который пытаться восстановить (например "comments").
        tail: строка, которой закрыть структуру после обрезки массива
              (например `'],"overall_sentiment":"neutral","overall_summary":""}'`).

    Returns:
        dict с распарсенными данными или None, если все попытки провалились.
    """
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()

    text = re.sub(r",\s*([}\]])", r"\1", text)
    text = re.sub(r"[\x00-\x1f]", " ", text)

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Попытка #2: «висячие» " → ёлочки. Heuristика: " после буквы/пробела
    # и до буквы — не граница JSON-строки, а кавычка внутри значения.
    repaired = re.sub(r'(?<=[\wА-Яа-яёЁ\s])"(?=[\wА-Яа-яёЁ])', "«", text)
    repaired = re.sub(r'(?<=[\wА-Яа-яёЁ])"(?=[\s\wА-Яа-яёЁ])', "»", repaired)
    try:
        return json.loads(repaired)
    except json.JSONDecodeError:
        pass

    # Попытка #3: восстановление обрезанного массива.
    if array_key and (truncated or array_key in text):
        m = re.search(rf'"{re.escape(array_key)}"\s*:\s*\[', text)
        if m:
            arr_start = m.end()
            depth = 0
            last_complete = -1
            i = arr_start
            while i < len(text):
                ch = text[i]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        last_complete = i
                elif ch == "]" and depth == 0:
                    break
                i += 1
            if last_complete > 0:
                rebuilt = text[: last_complete + 1] + tail
                try:
                    return json.loads(rebuilt)
                except json.JSONDecodeError:
                    pass

    return None

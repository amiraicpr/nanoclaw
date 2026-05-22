"""Анализ публикаций: сентимент, география, чиновники, классификация."""
import logging
from anthropic import Anthropic

from src.analysis._json_utils import parse_json_lenient
from src.storage.database import get_unanalyzed_posts, update_analysis

logger = logging.getLogger(__name__)

ANALYSIS_PROMPT = """Ты — аналитик медиамониторинга для хокимията города Ташкент. Проанализируй публикацию и извлеки метаданные.

Верни ТОЛЬКО JSON (без markdown, без пояснений):
{{
  "score": <-1.0..1.0>,
  "label": "<negative|neutral|positive>",
  "title_ru": "<заголовок на русском, до 120 символов; если оригинал на русском — дословная копия; если на узбекском/английском — перевод>",
  "summary": "<1-2 предложения на русском>",
  "topics": ["тема1", "тема2"],

  "city": "<название города или null>",
  "is_tashkent_city": <true если речь о городе Ташкент (не области)>,
  "is_tashkent_region": <true если речь о Ташкентской области>,
  "district": "<район Ташкента или null>",

  "hokimiyat_related": <true если связано с деятельностью хокимията/администрации>,
  "hokimiyat_level": "<city|district|region или null>",

  "officials": [
    {{"name": "ФИО", "position": "должность", "context": "positive|negative|neutral|mentioned"}}
  ],
  "author": "<автор статьи или null>",

  "issue_type": "<тип проблемы или null>",
  "topic_tags": ["тег1", "тег2"],

  "pr_action_required": <true если PR-команде хокимията нужно реагировать; см. правила ниже>,
  "pr_urgency": "<low|medium|high|critical или null>",
  "pr_action_type": "<comment_reply|official_post|press_release|monitor|no_action или null>",
  "pr_recommendation": {{
    "key_points": ["главные тезисы для ответа, 2-4 коротких пункта на русском"],
    "draft_response": "<черновик ответа от лица хокимията, 1-2 предложения на русском>"
  }}
}}

Типы проблем (issue_type):
- corruption — коррупция, взятки, злоупотребление
- infrastructure — дороги, мосты, инженерные сети
- utilities — ЖКХ: вода, газ, электричество, отопление
- transport — общественный транспорт, пробки, парковки
- construction — стройка, снос, уплотнительная застройка
- ecology — экология, загрязнение, вырубка деревьев
- land — земельные вопросы, самозахват
- healthcare — здравоохранение
- education — образование
- safety — безопасность, ДТП, преступность
- social — социальные проблемы
- budget — бюджет, тендеры, госзакупки
- demolition — снос зданий, выселение
- urban — благоустройство, озеленение, парки
- business — давление на бизнес, проверки
- other — прочее (только если не подходит ничего выше)
- null — если это не проблема

Районы Ташкента: Алмазарский, Бектемирский, Мирабадский, Мирзо-Улугбекский, Сергелийский, Учтепинский, Хамзинский, Чиланзарский, Шайхантахурский, Юнусабадский, Яккасарайский, Яшнабадский.

Правила:
- officials — ТОЛЬКО чиновники/ответственные лица (не журналисты, не спортсмены, не обычные граждане). Указывай context: negative если на них идёт критика/негатив.
- author — автор публикации (журналист), если указан в тексте.
- Чётко различай: город Ташкент ≠ Ташкентская область ≠ другие города Узбекистана.
- is_tashkent_city=true ТОЛЬКО если событие произошло в границах ГОРОДА Ташкент (12 районов). Янгиюль, Чирчик, Чиназ, Ангрен, Алмалык — это НЕ город Ташкент (is_tashkent_city=false). Ташкентская область — это is_tashkent_region=true, НЕ is_tashkent_city.
- hokimiyat_related=true ТОЛЬКО если речь о хокимияте ГОРОДА ТАШКЕНТ или его районов. Хокимияты Навои, Самарканда, Бухары и других городов — hokimiyat_related=false.
- Если текст на узбекском — summary всё равно на русском.
- title_ru обязателен, не оставляй null. Перевод должен быть естественным, без транслитерации.
- ВАЖНО: внутри текстовых полей JSON НЕ используй двойные кавычки ("). Используй «ёлочки» или одинарные '. Иначе JSON сломается.

ПРАВИЛА ДЛЯ pr_action_required (это критично — будь строгим):
Ставь pr_action_required=true ТОЛЬКО если выполняется хотя бы одно:
  1. Публикация содержит критику работы хокимията/чиновников/городских служб
  2. Содержит фактическую ошибку, неточность или дезинформацию о действиях властей
  3. Поднимает острую проблему (пробки, ЖКХ, экология, снос, коррупция, безопасность),
     по которой граждане ожидают реакцию хокимията
  4. Содержит обвинения в коррупции, злоупотреблениях, халатности
  5. Содержит прямые вопросы или требования к властям
  6. Содержит резонансный негативный комментарий-всплеск, который надо погасить

Ставь pr_action_required=false, если:
  - Нейтральный/позитивный репортаж об инициативах хокимията (анонс, открытие, отчёт)
  - Объявление, расписание, информационное сообщение
  - Простое упоминание хокимията без оценки и без проблемы
  - Публикация не про Ташкент или не про деятельность городских властей
  - Спорт, культура, погода без политического контекста

pr_urgency:
  - critical — крупный скандал/коррупция/ЧП, нужна срочная реакция в течение часа
  - high — острая критика или резонансная проблема, реакция в день публикации
  - medium — обычная критика или вопрос, ответ в течение 1-2 дней
  - low — незначительное или фоновое, ответ опционален

pr_action_type:
  - comment_reply — ответить в комментариях под публикацией (когда читатели задают вопросы)
  - official_post — опубликовать официальное заявление в своих каналах
  - press_release — выпустить пресс-релиз для СМИ
  - monitor — пока не реагировать, наблюдать развитие
  - no_action — реакция не требуется (используй когда pr_action_required=false)

pr_recommendation.key_points — конкретные тезисы для ответа: что объяснить,
  какие факты привести, что опровергнуть. Не общие фразы — конкретика.
pr_recommendation.draft_response — готовый черновик 1-2 предложения, который
  PR может скопировать и адаптировать.

Если pr_action_required=false, всё равно укажи pr_action_type="no_action"
и оставь pr_recommendation с пустыми key_points и draft_response="".

[{source}] {title}
{content}"""


def analyze_post(post: dict, client: Anthropic, model: str) -> dict | None:
    title = post.get("title", "")
    content = post.get("content", "")
    if not title and not content:
        return None

    if len(content) > 2000:
        content = content[:2000] + "..."

    prompt = ANALYSIS_PROMPT.format(
        source=post.get("source_name", ""),
        title=title,
        content=content,
    )

    for attempt in range(2):
        try:
            response = client.messages.create(
                model=model,
                max_tokens=1500,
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
                    f"JSON retry для поста {post.get('id')} (stop={response.stop_reason})"
                )
                continue
            logger.error(
                f"JSON ошибка для поста {post.get('id')} (stop={response.stop_reason})"
            )
            return None
        except Exception as e:
            logger.error(f"API ошибка для поста {post.get('id')}: {type(e).__name__}: {e}")
            return None


def analyze_new_posts(model: str = "claude-haiku-4-5"):
    """Анализирует все посты без метаданных.

    Authenticates via OneCLI proxy: `auth_token="placeholder"` makes the
    Anthropic SDK send `Authorization: Bearer …`, which is the header
    OneCLI's anthropic-typed secret injects with the real OAuth token. The
    legacy x-api-key path does not work because the secret in vault is an
    OAuth token, not an API key.
    """
    posts = get_unanalyzed_posts()
    if not posts:
        logger.info("Нет постов для анализа")
        return []

    try:
        client = Anthropic(auth_token="placeholder")
    except Exception as e:
        logger.error(f"Не удалось создать клиент Anthropic: {e}")
        return []

    logger.info(f"Анализ {len(posts)} постов моделью {model}")
    results = []

    for post in posts:
        result = analyze_post(post, client, model)
        if result:
            score = result.get("score") or 0  # null/missing → 0; protects `score < -0.3`
            label = result.get("label", "neutral")
            result["is_negative"] = score < -0.3 or label == "negative"

            update_analysis(post["id"], result)

            # Обогащаем пост для возврата
            post.update(result)
            results.append(post)

            # Лог
            flags = []
            if result.get("hokimiyat_related"):
                flags.append("ХОК")
            if result.get("is_tashkent_city"):
                flags.append("ТШК")
            if result.get("officials"):
                names = [o.get("name", "?") or "?" for o in result["officials"][:2]]
                flags.append(f"👤{','.join(names)}")
            if result.get("issue_type"):
                flags.append(result["issue_type"])

            flag_str = f" [{' | '.join(flags)}]" if flags else ""
            logger.info(
                f"  [{label}:{score:+.1f}]{flag_str} {post.get('title', '')[:50]}"
            )

    logger.info(f"Проанализировано: {len(results)} из {len(posts)}")
    return results

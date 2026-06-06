"""Анализ комментариев: сентимент, география, чиновники, жалобы."""
import logging
import os
from anthropic import Anthropic

from src.analysis.claude_cli_client import ClaudeCliClient
from src.analysis._json_utils import parse_json_lenient
from src.storage.database import (
    get_unanalyzed_comments,
    update_comment_analysis,
    update_comments_stats,
    get_connection,
)

_COMMENTS_TAIL = '],"overall_sentiment":"neutral","overall_summary":""}'

logger = logging.getLogger(__name__)

COMMENTS_PROMPT = """Ты — аналитик медиамониторинга хокимията Ташкента. Проанализируй комментарии к статье.

Для КАЖДОГО комментария верни анализ в JSON-массиве:
{{
  "comments": [
    {{
      "id": <id комментария>,
      "score": <-1.0..1.0>,
      "label": "<negative|neutral|positive>",
      "summary": "<суть комментария в 5-10 слов на русском>",
      "city": "<город или null>",
      "district": "<район Ташкента или null>",
      "officials": [{{"name": "ФИО", "context": "negative|positive|mentioned"}}],
      "issue_type": "<тип проблемы или null>",
      "is_complaint": <true если жалоба>,
      "is_question": <true если вопрос к властям>,
      "is_suggestion": <true если предложение/рекомендация>,
      "topic_tags": ["тег1"]
    }}
  ],
  "overall_sentiment": "<negative|neutral|positive|mixed>",
  "overall_summary": "<общий настрой комментариев, 1 предложение на русском>"
}}

Типы проблем: corruption, infrastructure, utilities, transport, construction, ecology, land, healthcare, education, safety, social, budget, demolition, urban, business, other, null.

Районы Ташкента: Алмазарский, Бектемирский, Мирабадский, Мирзо-Улугбекский, Сергелийский, Учтепинский, Хамзинский, Чиланзарский, Шайхантахурский, Юнусабадский, Яккасарайский, Яшнабадский.

Правила:
- is_complaint=true: жалоба на власти, состояние инфраструктуры, качество услуг
- is_question=true: вопрос к хокимияту/чиновникам
- is_suggestion=true: конструктивное предложение по улучшению
- officials: ТОЛЬКО чиновники/ответственные лица
- Комментарии — это мнения и НЕПРОВЕРЕННЫЕ утверждения граждан, не факты. Не делай из них выводов о том, что власти (без)действовали или (не) отреагировали.
- ВАЖНО: внутри текстовых полей JSON НЕ используй двойные кавычки ("). Используй «ёлочки» или одинарные '. Иначе JSON сломается.

Статья: [{source}] {title}

Комментарии:
{comments_text}

JSON:"""


def analyze_comments_batch(
    post_id: int,
    post_title: str,
    post_source: str,
    comments: list[dict],
    client: Anthropic,
    model: str,
) -> dict | None:
    """Анализирует batch комментариев к одному посту."""
    comments_text = "\n".join(
        f"[{c['id']}] {c['author'] or 'Аноним'}: {c['content']}"
        for c in comments
    )

    if len(comments_text) > 3000:
        comments_text = comments_text[:3000] + "..."

    prompt = COMMENTS_PROMPT.format(
        source=post_source,
        title=post_title,
        comments_text=comments_text,
    )

    for attempt in range(2):
        try:
            response = client.messages.create(
                model=model,
                max_tokens=2500,
                temperature=0,
                messages=[
                    {"role": "user", "content": prompt},
                    {"role": "assistant", "content": "{"},
                ],
            )
            text = "{" + response.content[0].text
            truncated = response.stop_reason == "max_tokens"

            parsed = parse_json_lenient(
                text,
                truncated=truncated,
                array_key="comments",
                tail=_COMMENTS_TAIL,
            )
            if parsed is not None:
                return parsed

            if attempt == 0:
                logger.warning(f"JSON retry для поста {post_id} (stop={response.stop_reason})")
                continue
            logger.error(f"JSON ошибка для поста {post_id} (stop={response.stop_reason})")
            return None
        except Exception as e:
            logger.error(f"API ошибка для поста {post_id}: {type(e).__name__}: {e}")
            return None


def analyze_all_comments(model: str = "claude-3-haiku-20240307"):
    """Анализирует все неанализированные комментарии."""
    comments = get_unanalyzed_comments()
    if not comments:
        logger.info("Нет комментариев для анализа")
        return []

    # Backend selection mirrors analyze_new_posts: claude_cli (default, reuses
    # the local Claude Code subscription — no ANTHROPIC_API_KEY needed) or
    # anthropic_api (direct SDK, needs a key / OneCLI proxy).
    backend = os.environ.get("ANALYSIS_BACKEND", "claude_cli").strip().lower()
    try:
        if backend == "anthropic_api":
            client = Anthropic()
        else:
            client = ClaudeCliClient()
    except Exception as e:
        logger.error(f"Не удалось создать клиент ({backend}): {e}")
        return []

    # Группируем по post_id
    by_post: dict[int, list[dict]] = {}
    for c in comments:
        pid = c["post_id"]
        by_post.setdefault(pid, []).append(c)

    logger.info(f"Анализ {len(comments)} комментариев к {len(by_post)} постам")
    results = []

    for post_id, post_comments in by_post.items():
        post_title = post_comments[0].get("post_title", "")
        post_source = post_comments[0].get("post_source", "")

        result = analyze_comments_batch(
            post_id, post_title, post_source, post_comments, client, model
        )
        if not result:
            continue

        # Обновляем каждый комментарий
        for c_analysis in result.get("comments", []):
            c_id = c_analysis.get("id")
            if c_id:
                update_comment_analysis(c_id, c_analysis)

        # Обновляем агрегат в posts
        overall = result.get("overall_sentiment", "neutral")
        overall_summary = result.get("overall_summary", "")
        total = len(post_comments)
        sentiment_str = f"{overall}|{overall_summary}" if overall_summary else overall
        update_comments_stats(post_id, total, sentiment_str)

        results.append(result)

        # Лог
        complaints = sum(
            1 for c in result.get("comments", []) if c.get("is_complaint")
        )
        flags = [f"{total} комм.", overall]
        if complaints:
            flags.append(f"{complaints} жалоб")
        logger.info(f"  Пост {post_id}: {' | '.join(flags)}")

    return results

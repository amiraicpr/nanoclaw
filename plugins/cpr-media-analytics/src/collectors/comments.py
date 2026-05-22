"""Сбор и анализ комментариев со страниц статей."""
import re
import json
import logging
from datetime import datetime

import httpx
from bs4 import BeautifulSoup

from src.storage.database import (
    insert_comment,
    update_comments_stats,
    get_posts_without_comments_check,
)
from src.collectors.utils import TZ_TASHKENT

logger = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept-Language": "ru,uz;q=0.9,en;q=0.8",
}


def fetch_page(url: str) -> BeautifulSoup | None:
    try:
        resp = httpx.get(url, headers=HEADERS, timeout=20, follow_redirects=True)
        resp.raise_for_status()
        return BeautifulSoup(resp.text, "html.parser")
    except Exception as e:
        logger.error(f"Ошибка загрузки {url}: {e}")
        return None


def parse_gazeta_comments(soup: BeautifulSoup, post_id: int, url: str) -> list[dict]:
    """Парсит комментарии со страницы gazeta.uz.

    Структура: комментарии встроены в HTML, автор в <h4>, текст в <p>,
    дата рядом, лайки/дизлайки как счётчики.
    """
    comments = []

    # Ищем блок комментариев — обычно div с id="comments" или class содержащий "comment"
    comment_section = (
        soup.find(id="comments")
        or soup.find(class_=re.compile(r"comment", re.I))
        or soup.find("section", class_=re.compile(r"comment", re.I))
    )

    if not comment_section:
        # Попробуем найти отдельные комментарии по структуре
        # gazeta.uz: аватар (no_avatar.png) + h4 (имя) + p (дата) + p (текст)
        avatars = soup.find_all("img", src=re.compile(r"avatar", re.I))
        if not avatars:
            return comments
        for avatar in avatars:
            parent = avatar.find_parent("div") or avatar.parent
            if not parent:
                continue
            comment = _extract_comment_from_block(parent, post_id, url)
            if comment:
                comments.append(comment)
        return comments

    # Ищем отдельные блоки комментариев внутри секции
    comment_blocks = comment_section.find_all(
        "div", class_=re.compile(r"comment(?!s)", re.I)
    )
    if not comment_blocks:
        # Пробуем по вложенным div
        comment_blocks = comment_section.find_all("div", recursive=False)

    for block in comment_blocks:
        comment = _extract_comment_from_block(block, post_id, url)
        if comment:
            comments.append(comment)

    return comments


def _extract_comment_from_block(block, post_id: int, url: str) -> dict | None:
    """Извлекает один комментарий из HTML-блока."""
    # Автор — обычно в h4 или strong/b
    author_tag = block.find("h4") or block.find("strong") or block.find("b")
    author = author_tag.get_text(strip=True) if author_tag else None

    # Текст комментария — самый длинный <p> в блоке
    paragraphs = block.find_all("p")
    content = ""
    date_str = None
    for p in paragraphs:
        text = p.get_text(strip=True)
        # Дата обычно короткая и содержит время
        if re.search(r"\d{1,2}:\d{2}", text) and len(text) < 50:
            date_str = text
        elif len(text) > len(content):
            content = text

    if not content or len(content) < 3:
        return None

    # Лайки/дизлайки
    likes = 0
    dislikes = 0
    for span in block.find_all("span"):
        text = span.get_text(strip=True)
        if text.isdigit():
            if likes == 0:
                likes = int(text)
            else:
                dislikes = int(text)

    # External ID для дедупликации
    ext_id = f"comment_{post_id}_{hash(content[:100])}"

    return {
        "post_id": post_id,
        "external_id": ext_id,
        "author": author,
        "content": content,
        "published_at": date_str,
        "likes": likes,
        "dislikes": dislikes,
        "is_reply": content.startswith("@"),
    }


def collect_comments_for_post(post: dict) -> list[dict]:
    """Собирает комментарии для одного поста."""
    url = post.get("url", "")
    post_id = post["id"]
    source = post.get("source_name", "")

    if not url:
        update_comments_stats(post_id, 0, "none")
        return []

    soup = fetch_page(url)
    if not soup:
        return []

    comments = []
    if source == "gazeta.uz":
        comments = parse_gazeta_comments(soup, post_id, url)

    # Добавляем информацию об источнике
    for c in comments:
        c["source_name"] = source
        c["source_url"] = url
        c["post_url"] = url

    # Сохраняем комментарии
    new_count = 0
    for c in comments:
        if insert_comment(c):
            new_count += 1

    # Обновляем статистику в posts
    total = len(comments)
    if total > 0:
        neg = sum(1 for c in comments if c.get("sentiment_label") == "negative")
        pos = sum(1 for c in comments if c.get("sentiment_label") == "positive")
        if neg > pos:
            sentiment = "negative"
        elif pos > neg:
            sentiment = "positive"
        else:
            sentiment = "mixed" if total > 0 else "none"
    else:
        sentiment = "none"

    update_comments_stats(post_id, total, sentiment)
    return comments


def collect_all_comments() -> dict:
    """Собирает комментарии для всех постов gazeta.uz без проверки."""
    posts = get_posts_without_comments_check()
    if not posts:
        logger.info("Нет постов для сбора комментариев")
        return {"total_posts": 0, "total_comments": 0}

    logger.info(f"Сбор комментариев для {len(posts)} постов")
    total_comments = 0

    for post in posts:
        comments = collect_comments_for_post(post)
        if comments:
            total_comments += len(comments)
            logger.info(f"  {post['url'][:60]}: {len(comments)} комментариев")
        else:
            logger.debug(f"  {post['url'][:60]}: нет комментариев")

    logger.info(f"Всего собрано комментариев: {total_comments} из {len(posts)} постов")
    return {"total_posts": len(posts), "total_comments": total_comments}

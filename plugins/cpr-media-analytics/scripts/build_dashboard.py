#!/usr/bin/env python3
"""Render an HTML dashboard from the CPR analytics DB.

Standalone — no Flask, no FastAPI. Just generates a static HTML page that
auto-refreshes via a meta-tag. Intended to be invoked by a launchd job
every 5 minutes. Output goes to /workspace/extra/cpr-data/dashboard.html
so it's reachable from inside any agent container that mounts cpr-data.

Phone-friendly viewport; sections collapsed by sane defaults.
"""
import json
import sqlite3
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

DB_PATH = Path(__file__).parent.parent / "data" / "cpr_analytics.db"
OUT_PATH = Path(__file__).parent.parent / "data" / "dashboard.html"
TZ_TASHKENT = timezone(timedelta(hours=5))


def fmt(dt_str: str) -> str:
    """Reformat ISO timestamp → short Tashkent-local form."""
    if not dt_str:
        return "—"
    try:
        if "+" in dt_str or dt_str.endswith("Z"):
            dt = datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
        else:
            dt = datetime.fromisoformat(dt_str).replace(tzinfo=timezone.utc)
        return dt.astimezone(TZ_TASHKENT).strftime("%d %b %H:%M")
    except Exception:
        return dt_str[:16]


def render() -> str:
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    now_tashkent = datetime.now(TZ_TASHKENT)

    total = conn.execute("SELECT count(*) FROM posts").fetchone()[0]
    by_type = conn.execute(
        "SELECT source_type, count(*) c FROM posts GROUP BY source_type ORDER BY c DESC"
    ).fetchall()
    analyzed = conn.execute(
        "SELECT count(*) FROM posts WHERE analyzed_at IS NOT NULL"
    ).fetchone()[0]
    last_24h = conn.execute(
        "SELECT source_type, count(*) c FROM posts "
        "WHERE collected_at > datetime('now', '-1 day') GROUP BY source_type ORDER BY c DESC"
    ).fetchall()
    last_1h_total = conn.execute(
        "SELECT count(*) FROM posts WHERE collected_at > datetime('now', '-1 hour')"
    ).fetchone()[0]
    latest_post = conn.execute("SELECT max(collected_at) FROM posts").fetchone()[0]

    sent_today = conn.execute(
        "SELECT sentiment_label, count(*) c FROM posts "
        "WHERE collected_at > datetime('now', '-1 day') AND sentiment_label IS NOT NULL "
        "GROUP BY sentiment_label ORDER BY c DESC"
    ).fetchall()

    hok_24h = conn.execute(
        "SELECT count(*) FROM posts "
        "WHERE collected_at > datetime('now', '-1 day') AND hokimiyat_related=1"
    ).fetchone()[0]
    hok_recent = conn.execute(
        "SELECT source_name, source_type, title, sentiment_label, district, "
        "  collected_at, url "
        "FROM posts "
        "WHERE hokimiyat_related=1 "
        "ORDER BY collected_at DESC LIMIT 15"
    ).fetchall()

    top_sources_24h = conn.execute(
        "SELECT source_name, source_type, count(*) c FROM posts "
        "WHERE collected_at > datetime('now', '-1 day') "
        "GROUP BY source_name, source_type ORDER BY c DESC LIMIT 12"
    ).fetchall()

    cron_health = "🟢 OK" if latest_post and (
        datetime.now(timezone.utc) - datetime.fromisoformat(latest_post.replace("Z", "+00:00") if "Z" in latest_post else latest_post).replace(tzinfo=timezone.utc)
    ) < timedelta(hours=6) else "🔴 STALE"

    conn.close()

    # Sentiment bar
    sent_map = {row["sentiment_label"]: row["c"] for row in sent_today}
    sent_total = sum(sent_map.values()) or 1
    sent_bar = (
        f'<div class="sent-bar">'
        f'<span class="sent-pos" style="flex:{sent_map.get("positive",0)}">+{sent_map.get("positive",0)}</span>'
        f'<span class="sent-neu" style="flex:{sent_map.get("neutral",0)}">·{sent_map.get("neutral",0)}</span>'
        f'<span class="sent-neg" style="flex:{sent_map.get("negative",0)}">−{sent_map.get("negative",0)}</span>'
        f'</div>'
    )

    rows_html = []
    for r in hok_recent:
        label = r["sentiment_label"] or "?"
        emoji = {"negative": "🔴", "neutral": "⚪", "positive": "🟢"}.get(label, "❓")
        district = f' · {r["district"]}' if r["district"] else ""
        title = (r["title"] or "")[:140]
        url = r["url"] or ""
        link = f' <a href="{url}" target="_blank">↗</a>' if url else ""
        rows_html.append(
            f'<tr><td>{emoji}</td><td class="src">{r["source_name"]}</td>'
            f'<td>{title}{link}</td><td class="when">{fmt(r["collected_at"])}{district}</td></tr>'
        )

    sources_rows = []
    for r in top_sources_24h:
        icon = {"telegram": "✈️", "web": "🌐", "rss": "📰"}.get(r["source_type"], "")
        sources_rows.append(
            f'<tr><td>{icon}</td><td>{r["source_name"]}</td><td class="num">{r["c"]}</td></tr>'
        )

    return f"""<!DOCTYPE html>
<html lang="ru"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="300">
<title>CPR Media Dashboard — {now_tashkent.strftime("%d %b %H:%M")}</title>
<style>
  :root {{ --bg:#0f1419; --panel:#1a2332; --text:#e4e7eb; --muted:#8a96a8;
           --accent:#09b3e1; --pos:#22c55e; --neg:#ef4444; --neu:#94a3b8; }}
  * {{ box-sizing: border-box; }}
  body {{ font-family: -apple-system, system-ui, sans-serif; max-width: 900px;
          margin: 0 auto; padding: 16px; background: var(--bg); color: var(--text);
          line-height: 1.4; font-size: 15px; }}
  h1 {{ color: var(--accent); border-bottom: 2px solid var(--accent); padding-bottom: 8px;
        font-size: 22px; margin: 0 0 4px; }}
  h2 {{ color: var(--accent); font-size: 16px; margin: 24px 0 10px;
        border-left: 3px solid var(--accent); padding-left: 8px; }}
  .sub {{ color: var(--muted); font-size: 12px; margin: 0 0 16px; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
           gap: 10px; margin: 12px 0; }}
  .metric {{ background: var(--panel); padding: 12px; border-radius: 8px;
             border-left: 3px solid var(--accent); }}
  .metric .lbl {{ font-size: 11px; color: var(--muted); text-transform: uppercase;
                  letter-spacing: 0.5px; }}
  .metric .val {{ font-size: 22px; font-weight: 700; margin-top: 4px; }}
  .metric.warn {{ border-left-color: var(--neg); }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px;
           background: var(--panel); border-radius: 8px; overflow: hidden; }}
  th, td {{ padding: 8px 10px; text-align: left; border-bottom: 1px solid #2a3a52; }}
  th {{ background: #233248; color: var(--muted); font-weight: 500; font-size: 11px;
        text-transform: uppercase; }}
  tr:last-child td {{ border-bottom: none; }}
  td.src {{ color: var(--accent); font-size: 12px; white-space: nowrap; }}
  td.when {{ color: var(--muted); font-size: 11px; white-space: nowrap; }}
  td.num {{ text-align: right; font-weight: 600; }}
  a {{ color: var(--accent); text-decoration: none; }}
  .sent-bar {{ display: flex; height: 28px; border-radius: 6px; overflow: hidden;
               margin: 8px 0 4px; font-size: 13px; }}
  .sent-bar span {{ display: flex; align-items: center; justify-content: center;
                    color: #fff; font-weight: 600; padding: 0 4px; }}
  .sent-pos {{ background: var(--pos); }}
  .sent-neu {{ background: var(--neu); }}
  .sent-neg {{ background: var(--neg); }}
  .health {{ display: inline-block; padding: 4px 10px; background: var(--panel);
             border-radius: 4px; font-size: 12px; margin-left: 8px; }}
</style></head><body>

<h1>📊 CPR Media Dashboard <span class="health">{cron_health}</span></h1>
<div class="sub">Обновлено {now_tashkent.strftime("%d %B %Y, %H:%M")} Tashkent · авто-refresh 5 мин · последний пост: {fmt(latest_post)}</div>

<div class="grid">
  <div class="metric"><div class="lbl">Всего постов</div><div class="val">{total:,}</div></div>
  <div class="metric"><div class="lbl">Проанализировано</div><div class="val">{analyzed:,}</div></div>
  <div class="metric"><div class="lbl">За последний час</div><div class="val">{last_1h_total}</div></div>
  <div class="metric"><div class="lbl">Хокимият за 24ч</div><div class="val">{hok_24h}</div></div>
</div>

<h2>Sentiment за 24 часа</h2>
{sent_bar}
<div class="sub">🟢 positive · ⚪ neutral · 🔴 negative</div>

<h2>За 24 часа по типам</h2>
<div class="grid">""" + "".join(
        f'<div class="metric"><div class="lbl">{r["source_type"]}</div><div class="val">{r["c"]}</div></div>'
        for r in last_24h
    ) + f"""</div>

<h2>Топ источников за 24ч</h2>
<table><thead><tr><th></th><th>Источник</th><th>Постов</th></tr></thead>
<tbody>{''.join(sources_rows)}</tbody></table>

<h2>🏛️ Свежее по хокимияту</h2>
<table><thead><tr><th></th><th>Источник</th><th>Заголовок</th><th>Когда</th></tr></thead>
<tbody>{''.join(rows_html)}</tbody></table>

<div class="sub" style="margin-top: 30px;">DB: {DB_PATH.name} · generated by {Path(__file__).name}</div>

</body></html>"""


def main() -> int:
    if not DB_PATH.exists():
        print(f"ERROR: DB not found at {DB_PATH}", file=sys.stderr)
        return 1
    html = render()
    OUT_PATH.write_text(html, encoding="utf-8")
    print(f"wrote {len(html):,} bytes to {OUT_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

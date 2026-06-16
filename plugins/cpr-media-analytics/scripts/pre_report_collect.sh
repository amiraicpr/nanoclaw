#!/bin/bash
# Пред-отчётный сбор: Instagram+YouTube (Apify) + комментарии TG (userbot).
# Запускается launchd com.cpr.social ДО утреннего/вечернего отчёта.
cd /Users/amirai/cpr-media-analytics || exit 1
PY=.venv/bin/python
"$PY" run.py collect-social      2>&1 | tail -3
"$PY" run.py collect-tg-comments 2>&1 | tail -3

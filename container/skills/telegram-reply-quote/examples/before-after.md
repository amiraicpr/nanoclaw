# Before / After

A side-by-side of what the agent actually sees inside its prompt.

## Scenario

Mila publishes a daily AI news digest at 09:00. It's ~1200 tokens long,
covers six stories. The operator opens Telegram at lunch, taps and holds
on one specific sentence: *«Cursor выпустил Composer 2.5 — своя модель ×7
compute на базе Kimi K2»*. Telegram puts the fragment in a quote bubble
above the reply input. The operator types: *«Расскажи подробнее, какой
рост ×7 имеется в виду?»* and sends.

## Before this skill — agent sees:

```xml
<message id="183745" from="Шахруз" time="13:42">
  <quoted_message from="Mila">
🌅 *AI-сводка утро — 19 мая*

Скан 80 постов / 30ч. Сильный понедельник.

⚡ *Важно для нас (top-3)*

1. *Cursor выпустил Composer 2.5* — своя модель ×7 compute на базе Kimi
K2 + 7B param distillation. Раньше использовали Claude напрямую, теперь
hybrid. По бенчмаркам обгоняет GPT-4o на code-review задачах.

2. *Маск проиграл OpenAI в суде* — отклонен иск об "отступлении от
charitable mission". OpenAI продолжает текущий путь.

3. *Open Design (44К stars)* — fork ComfyUI с visual-flow редактором.

... (ещё ~800 токенов про остальные истории и метрики канала) ...

Что хочешь обсудить?
  </quoted_message>
  Расскажи подробнее, какой рост ×7 имеется в виду?
</message>
```

Agent has to re-parse the entire digest to figure out the operator is
asking about Cursor's compute multiplier specifically.

## After this skill — agent sees:

```xml
<message id="183745" from="Шахруз" time="13:42">
  <quoted_message from="Mila" type="selected">Cursor выпустил Composer 2.5 — своя модель ×7 compute на базе Kimi K2</quoted_message>
  Расскажи подробнее, какой рост ×7 имеется в виду?
</message>
```

Unambiguous. The agent immediately knows: focused question about the
Composer 2.5 compute claim. Doesn't need to scan the full digest. Replies
faster, more relevantly, and uses ~30 tokens of context instead of 1200.

## What changed in the rendering

| Aspect | Before | After |
|---|---|---|
| Inner text | full original message | only the selected fragment |
| XML attribute | `<quoted_message from="X">` | `<quoted_message from="X" type="selected">` |
| Token cost | ~1200 | ~30 |
| Agent disambiguation | needed | not needed |

## Plain reply (no selection) — unchanged

If the operator replies to the same digest without selecting any
fragment, both versions of the formatter produce identical output:

```xml
<quoted_message from="Mila">
... (full original) ...
</quoted_message>
```

The skill is purely additive — it adds the `type="selected"` path; the
plain path is untouched.

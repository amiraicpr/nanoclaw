# Silence-as-response — three example flows

Text replies are expensive. The reader pays attention; the writer (here,
the agent) pays tokens; the chat scrolls. Reactions are cheap. The whole
point of this skill is to make reactions the default for «yes / no / seen /
important» traffic so text only carries the things that genuinely need
prose.

«Silence-as-response» is the rule that makes this work: when the operator
reacts 👍 to an agent message and sends nothing else, the agent's correct
behaviour is to **do nothing** — just internally note the approval. Replying
with «Спасибо!» or «Готова к следующей задаче» defeats the entire purpose.

The skill encodes this. The examples below show it in action.

---

## Flow 1 — Quick task with approval

```
Operator (text):  Сделай draft поста про новый курс, отложи в Drafts.
Agent (reaction): 👀                                        ← read receipt, immediate
Agent (text):     *Draft:*
                  > Привет, друзья! ...
                  Сохранила в /workspace/drafts/2026-05-19-course.md.
Agent (reaction): ✅                                        ← changes 👀 → ✅ when done

Operator (reaction on agent's text): 👍                     ← approval, no text

Agent:            <silence>                                  ← CORRECT BEHAVIOUR
```

Total operator effort: one initial text + one long-press. Total agent text
output: one draft. No «спасибо», «принято», «хорошо», «жду следующее».

If the operator wanted to keep going they'd say so directly («ещё один
draft про вебинар»). Silence after 👍 means «task done, moving on».

---

## Flow 2 — Course-correction via ❌

```
Operator (text):  Найди мне три варианта названия для курса по копирайтингу.
Agent (reaction): 👀
Agent (text):     Три варианта:
                  1. «Копирайтинг для тех, кто хочет писать»
                  2. «Слова, которые продают»
                  3. «Конверсионный текст за 30 дней»

Operator (reaction on agent's text): ❌                     ← rejection, no text

Agent (text):     Поняла, не туда. Скажи, какой посыл хочешь усилить — лёгкость,
                  результат, скорость? Подберу под него.
Agent (reaction): 🤔                                        ← signal: waiting for clarification
```

The ❌ alone was enough — no need for the operator to type «не подходит,
переделай». The agent reads the rejection, immediately apologises in a
short message, and asks a focused follow-up. The 🤔 reaction on her own
last message reinforces «нужна доп. инфа».

---

## Flow 3 — Important fact, save to memory

```
Operator (text):  Запомни: новый клиент Назиржон Хошимов, владелец сети чайхан в Ташкенте.
                  Стиль общения — узбекский с прослойками русского, очень формальный.
Agent (reaction): 👀
Agent (text):     Записала Назиржона в /workspace/customers.md + добавила пометку
                  про стиль общения в /workspace/CLAUDE.local.md. Если он напишет в
                  один из каналов, я буду общаться формально по-узбекски.
Agent (reaction): ✅

Operator (reaction on agent's text): ❤️                     ← «это важно — отметь»

Agent:            <internal action>                          ← upgrades the note
                                                              in CLAUDE.local.md
                                                              from a one-liner to a
                                                              dedicated section
                                                              «Назиржон Хошимов —
                                                              VIP клиент». No text reply.
```

The ❤️ is a signal to **escalate the importance** of what was just
discussed, not a request for acknowledgement. The agent does the
internal work and stays silent. Next time Назиржон comes up, the local
memory has a stronger entry.

---

## Anti-pattern — what NOT to do

```
Operator (reaction): 👍
Agent (text):       Спасибо! Если будут ещё задачи — пиши, я на связи. ❤️
```

This is wrong on three levels:

1. **Text reply to a reaction-only inbound.** The operator asked for
   nothing.
2. **Unnecessary affirmation.** «Спасибо» / «жду задачи» — both empty
   tokens.
3. **Closing 💛 from the agent.** Now there's a reaction war: the operator
   has to either react back (more keystrokes) or scroll past (the very
   thing reactions were meant to avoid).

If you find the agent doing this — the per-group `CLAUDE.local.md` needs a
reinforcement clause (see `installation/04-troubleshooting.md` issue #5).

---

## Why this matters at scale

In Mila's case, on an average day, ~30% of operator messages are
acknowledgements or short approvals. Before this skill, that meant ~30%
of replies were Mila saying «спасибо / поняла / отлично / жду / ок». After
this skill, those 30% become reactions — zero replies, zero tokens, zero
scroll. The remaining 70% of conversation is real work.

That's the actual value: not the emojis themselves, but the conversational
discipline they enable.

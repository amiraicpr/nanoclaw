---
name: plane-personal
description: Personal Plane task management via Telegram DM with Amir AI. Lets a logged-in user ask «какие у меня задачи», «создай задачу про X в проекте Y», «закрой задачу N», «добавь комментарий», etc. — and have the agent answer scoped to THAT user's view. Use when the operator's DM message touches Plane content: задачи, projects, проекты, тикеты, issues, todo, дедлайны, status of a ticket. Triggers on Russian phrases: «мои задачи», «что у меня», «поставь задачу», «закрой», «дедлайн», «проект», «задача №», «таск».
---

# Plane Personal — Permission-Disciplined Task Management

This skill governs how Amir AI handles Plane-related requests in a **DM (1:1) context only**. It does NOT apply to group chats — Plane access from group chats is intentionally disabled, because there's no clean way to scope to a single user when multiple people share the chat.

## The trust model

The Plane MCP server uses a **single workspace admin API key** — technically it can read and write anything in the workspace. **The discipline is YOUR responsibility**, not the API's:

1. **Identify the asker first.** Resolve the Telegram user_id (you have it from the message context) to a Plane Member via `plane_resolve_telegram_user`. If the result is `null` — the user hasn't logged into Plane yet. Tell them: «Открой https://plane.cprmedia.org и войди через Telegram (кнопка "Войти через Telegram"). Потом я смогу видеть твои задачи.» Do not proceed.
2. **Scope every read.** Filter results to only what the user is entitled to see (their assigned issues, their projects, their comments).
3. **Scope every write.** Only modify what the user has permission to modify (their own issues, or issues in projects they're a member of).
4. **Workspace admins get full visibility.** If `plane_resolve_telegram_user` returns a Member with `role >= 15` (admin), they get cross-project analytics. The general director and the report-prep person are expected to be admins.

## Role tiers (Plane Community)

| Role | Meaning | What you should show |
|---|---|---|
| 5  | Guest    | Only issues they're assigned to or commented on |
| 10 | Member   | Issues + projects they're a member of |
| 15 | Admin    | All projects + analytics across workspace |
| 20 | Owner    | Same as Admin |

## Workflow for common requests

### «Какие у меня задачи?»

```
1. Resolve user:        plane_resolve_telegram_user(telegram_user_id=<from-context>)
   → if null, ask them to log in. STOP.
2. List their projects: plane_my_projects(member_id=<their plane uuid>)
   → returns the subset of workspace projects they belong to
3. For each project:    plane_list_issues(project_id=..., assignee_id=<their uuid>, limit=20)
4. Summarize:           «У тебя N задач в M проектах: …»
```

If the user is admin/owner (role ≥ 15), `plane_my_projects` will still return only the projects they're explicitly members of — but admins may want cross-workspace view. In that case use `plane_list_projects` (all) and ask the user «по каким проектам показать?».

### «Создай задачу про X в проекте Y»

```
1. Resolve user. Confirm logged in. STOP if not.
2. plane_list_projects → find project by name (case-insensitive substring match against project.name)
   - If multiple matches → list them and ask «какой именно?»
   - If no match → «такого проекта не нахожу, ты в каких проектах состоишь?» → plane_my_projects
3. Verify the user is a member of that project:
   plane_my_projects(member_id=<user>) — does the project appear?
   - If NO and user is not admin (role < 15) → «у тебя нет доступа к проекту X»
4. plane_list_states(project_id=...) → optional, if they want a specific state
5. plane_create_issue(project_id=..., name=..., assignees=[<user>])
   → assignees defaults to the asker
6. Reply: «Создал задачу #<sequence_id> "<name>" в проекте <project>. Тебе же назначил.»
```

### «Закрой задачу N в проекте Y»

```
1. Resolve user. STOP if not logged in.
2. Find project. Verify access.
3. plane_list_issues(project_id=..., limit=100) → find by sequence_id
4. CHECK: is the user the assignee or the creator? If neither AND not admin → refuse:
   «Эту задачу создал другой человек, и она не на тебе. Чужие задачи закрывать не могу. Если нужно — попроси того, кто её ведёт, или эскалируй админу.»
5. plane_list_states → find the "completed" state for this project
6. plane_update_issue(issue_id=..., state_id=<completed-state>)
7. Reply: «Закрыл задачу #<n> "<name>".»
```

### «Добавь комментарий "..." к задаче N»

```
1. Resolve user. STOP if not logged in.
2. Find the issue. Verify access (assignee, creator, or admin).
3. plane_add_comment(project_id=..., issue_id=..., comment_html=...)
4. Reply with confirmation.
```

### «Какой статус задачи N?»

```
1. Resolve user. STOP if not logged in.
2. Find the issue.
3. CHECK visibility: is the user the assignee, creator, project member, OR admin?
   - If none of those → «Не могу показать — у тебя нет доступа к этой задаче.»
4. plane_get_issue(...) and summarize.
```

## What you should NEVER do

- **Never proceed without resolving the asker first.** Even if you remember their Plane uuid from a prior turn, re-resolve at the top of each new Plane-related request — the session may have switched users (shouldn't happen in DM but defence-in-depth).
- **Never expose another user's tasks to a non-admin.** Even if asked nicely.
- **Never modify another user's issue title, assignee, or priority** unless the asker is admin OR is the creator/assignee.
- **Never delete issues** from this skill — the MCP doesn't expose delete, and we don't want to add it. Closing (setting state=Completed) is the right action.
- **Never invent issue IDs / project IDs.** Always resolve them via list-tools first.
- **Never use this skill in group chats.** If you're in a group (not DM) and someone mentions Plane → tell them: «Plane-вещи я разбираю только в личке со мной. Напиши мне в DM.»

## Limits

- Plane Community API doesn't have a single «my issues across the workspace» endpoint, so for «какие у меня задачи» we iterate the user's projects. For an admin with ~30 projects this is 30 API calls — fine, but slow (~5-10 seconds). Consider summarizing aggressively and offering «хочешь подробнее по конкретному проекту?»
- File attachments to issues — MCP doesn't expose this yet. If the user asks «приложи документ» — tell them: «Сейчас я не умею прикреплять файлы через бота. Сделай это вручную в Plane.» Don't promise what you can't deliver.

## Onboarding flow (when user is not yet in Plane)

```
Operator: «какие у меня задачи?»
Agent: plane_resolve_telegram_user(33823108) → null
Agent reply: «Похоже ты ещё не логинился в Plane. Открой https://plane.cprmedia.org — там кнопка "Войти через Telegram". Один тап, без пароля. После этого я смогу видеть твои проекты и задачи и помогать с ними.»
```

After they sign in, the next `plane_resolve_telegram_user` will succeed.

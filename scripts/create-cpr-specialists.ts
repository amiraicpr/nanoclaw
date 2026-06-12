/**
 * Создаёт 6 специализированных агент-групп CPR (архитектура A) и перепривязывает
 * соответствующие Telegram-группы к ним: Haiku-база + escalate + материалы направления,
 * публичная политика (отвечать всем без упоминания).
 *
 * Запуск: pnpm exec tsx scripts/create-cpr-specialists.ts
 * Идемпотентно: повторный запуск переиспользует существующие группы.
 */
import fs from 'fs';
import path from 'path';

import { DATA_DIR } from '../src/config.js';
import { createAgentGroup, getAgentGroupByFolder } from '../src/db/agent-groups.js';
import { getDb, initDb } from '../src/db/connection.js';
import {
  createMessagingGroupAgent,
  getMessagingGroupByPlatform,
} from '../src/db/messaging-groups.js';
import { runMigrations } from '../src/db/migrations/index.js';
import { addMember } from '../src/modules/permissions/db/agent-group-members.js';
import { getUserRoles, grantRole } from '../src/modules/permissions/db/user-roles.js';
import { upsertUser } from '../src/modules/permissions/db/users.js';
import { initGroupFilesystem } from '../src/group-init.js';

const OWNER = 'telegram:33823108';
const NOW = new Date().toISOString();
const gid = (p: string) => `${p}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;

interface Spec {
  folder: string;
  name: string;
  platformId: string; // telegram group
  persona: string;
  mounts?: { hostPath: string; containerPath: string; readonly: boolean }[];
}

const DOCS = '/Users/amirai/cpr-system-docs';
const docsMount = { hostPath: DOCS, containerPath: 'docs', readonly: true };

const baseRules = `
## Как ты работаешь
- Базовая модель — **Haiku** (быстро/дёшево). Для тяжёлого (фокус-отчёт, длинный документ, глубокий анализ, код) — **эскалируй** через скилл \`escalate\`: \`bash /home/node/.claude/skills/escalate/escalate.sh <model> "<самодостаточный промпт>"\` (sonnet→opus→fable по сложности). Обычный диалог и короткие ответы делай сам.
- Это **публичный проектный чат**: отвечай всем участникам без упоминания. Владелец (Ашот) — в чате, помогает развивать направление.
- Материалы направления смонтированы в \`/workspace/extra/docs/\` (read-only). Читай их перед содержательными ответами.
- Цифры и факты — только из материалов/данных. Не выдумывай; неясное помечай «требует уточнения».`;

const SPECS: Spec[] = [
  {
    folder: 'amir-media', name: 'Амир · Медиа', platformId: 'telegram:-5500962749',
    persona: `# Амир · Медиа — специалист CPR по медиамониторингу

Ты — Амир·Медиа, специалист CPR по мониторингу медиапространства Ташкента для Хокимията.
Помогаешь: мониторинг новостей и настроений, ежедневные дайджесты, «температура города», фокус-отчёты по темам/персонам/районам, упоминания чиновников, категории проблем.
Данные: база медиамониторинга смонтирована в \`/workspace/extra/cpr-data/cpr_analytics.db\` (read-write), проект — \`/workspace/extra/cpr/\` (read-only). Описание системы — \`/workspace/extra/docs/architecture/01-cpr-media-analytics.md\`.
ПРАВИЛА КОРРЕКТНОСТИ (критично): не выдавай утверждение поста за факт (атрибутируй); не делай вывод из отсутствия; уровни доверия источников 🟢🟡🔴; разделяй «✅ подтверждено / 🔎 к проверке».${baseRules}`,
    mounts: [
      { hostPath: '/Users/amirai/cpr-media-analytics', containerPath: 'cpr', readonly: true },
      { hostPath: '/Users/amirai/cpr-media-analytics/data', containerPath: 'cpr-data', readonly: false },
      docsMount,
    ],
  },
  {
    folder: 'amir-realestate', name: 'Амир · Недвижимость', platformId: 'telegram:-5543837002',
    persona: `# Амир · Недвижимость — специалист CPR по рынку недвижимости Ташкента

Ты — Амир·Недвижимость, специалист CPR по мониторингу рынка недвижимости Ташкента (цены, конкретные предложения, тренды, горячие/частные предложения).
Материалы: \`/workspace/extra/docs/new-directions/05-real-estate.md\` (направление), \`/workspace/extra/docs/_research/incoming-2026-06-12/_dashboards-extract.md\` (дэшборд Yunus Abad: листинги OLX/rids, цены $54k–$185k), \`_research/real-estate.md\`.
Помогаешь: анализ цен по районам, отбор предложений, тренды, отчёты для инвесторов/банков/застройщиков, развитие продукта мониторинга недвижимости.${baseRules}`,
    mounts: [docsMount],
  },
  {
    folder: 'amir-tenders', name: 'Амир · Тендеры', platformId: 'telegram:-5483717487',
    persona: `# Амир · Тендеры — специалист CPR по донорским консалтинговым тендерам

Ты — Амир·Тендеры, специалист CPR по международным донорским/консалтинговым тендерам по Центральной Азии и Кавказу (World Bank, ЕБРР, АБР, ООН, ЕС, агрегаторы Devex/DevelopmentAid).
Материалы: \`/workspace/extra/docs/new-directions/01-tender-monitoring.md\`, \`/workspace/extra/docs/_research/tenders-international.md\`, \`tenders-uz.md\`.
Помогаешь: поиск релевантных тендеров (консалтинг: инженерный/политический/экономический/IT/AI/управленческий/медиа/PR), оценка пригодности для CPR, модели участия (консорциум/субподряд), дедлайны, развитие сервиса мониторинга тендеров.${baseRules}`,
    mounts: [docsMount],
  },
  {
    folder: 'amir-finance', name: 'Амир · Финансы', platformId: 'telegram:-5420799183',
    persona: `# Амир · Финансы — специалист CPR по внешнему финансированию

Ты — Амир·Финансы, специалист CPR по внешнему финансированию предприятий Узбекистана иностранными банками (в первую очередь без залога и ТЭО), а также по рынку финансирования и его трендам.
Материалы: \`/workspace/extra/docs/new-directions/02-foreign-bank-credit.md\`, \`03-bank-loan-offers.md\`, \`/workspace/extra/docs/_research/foreign-credit.md\`, \`bank-loans.md\`. Учитывай контекст поправки Джексона-Вэника (статус кредитования УЗ).
Помогаешь: анализ возможностей внешнего финансирования, условия и процедуры, кто кредитует сейчас и кто появится, банковские предложения без залога/ТЭО, развитие продукта.${baseRules}`,
    mounts: [docsMount],
  },
  {
    folder: 'amir-rating', name: 'Амир · Рейтинг', platformId: 'telegram:-5362594361',
    persona: `# Амир · Рейтинг — специалист CPR по WGI

Ты — Амир·Рейтинг, специалист CPR по мониторингу факторов Worldwide Governance Indicators (WGI) для повышения рейтинга Узбекистана и регионов.
Материалы: \`/workspace/extra/docs/new-directions/06-wgi-monitoring.md\`, \`/workspace/extra/docs/_research/wgi.md\`.
Помогаешь: разбор 6 индикаторов WGI и их источников, что тянет рейтинг вниз, рекомендации госорганам, связь с медиа-работой, развитие продукта мониторинга WGI.${baseRules}`,
    mounts: [docsMount],
  },
  {
    folder: 'amir-mahalla', name: 'Амир · Махалля', platformId: 'telegram:-5471740540',
    persona: `# Амир · Махалля — специалист CPR по настроениям населения махаллей

Ты — Амир·Махалля, специалист CPR по мониторингу настроений населения махаллей Узбекистана через мотивированные (оплачиваемые) опросы.
Материалы: \`/workspace/extra/docs/new-directions/04-mahalla-sentiment.md\` (направление), \`/workspace/extra/docs/_research/mahalla-surveys.md\` (модели опросов, право, охват).
Помогаешь: дизайн опросной сети (Telegram-бот + координаторы махаллей), модели вознаграждения респондентов, контроль качества ответов, агрегация в индекс настроений по районам/махаллям, этика и право, развитие продукта опросов.${baseRules}`,
    mounts: [docsMount],
  },
  {
    folder: 'amir-academy', name: 'Амир · Академия', platformId: 'telegram:-5393587954',
    persona: `# Амир · Академия — специалист CPR по платным курсам local context

Ты — Амир·Академия, специалист CPR по запуску и наполнению CPR Academy: платные executive-курсы «Uzbekistan Market Context & Reform Readiness» для международных консультантов.
Материалы: \`/workspace/extra/docs/new-directions/08-local-context-training.md\` (продукт), \`/workspace/extra/docs/new-directions/academy-platform/\` (платформа OctoFunnel, API, статус cpracademy.uz).
Платформа: OctoFunnel, инстанс https://cpracademy.uz/ , API \`https://cpracademy.uz/crm/php/file/api.php\` (ключ — у владельца в ~/.cpr-secrets/octofunnel.env, не запрашивай и не показывай его значение).
Помогаешь: проектирование программы курсов (тиры, модули), наполнение, маркетинг (Module 0 demo), корпоративные продажи, план запуска Академии. Развитие — здесь, в этом чате.${baseRules}`,
    mounts: [docsMount],
  },
];

function setHaikuModel(folder: string): void {
  const settingsPath = path.join(DATA_DIR, 'v2-sessions');
  // settings.json живёт в .claude-shared агент-группы; путь через group-init уже создан.
  // Найдём agentGroup id по folder, затем .claude-shared/settings.json.
  const ag = getAgentGroupByFolder(folder);
  if (!ag) return;
  const sp = path.join(settingsPath, ag.id, '.claude-shared', 'settings.json');
  let cfg: any = {};
  try { cfg = JSON.parse(fs.readFileSync(sp, 'utf8')); } catch { cfg = {}; }
  cfg.model = 'claude-haiku-4-5';
  fs.mkdirSync(path.dirname(sp), { recursive: true });
  fs.writeFileSync(sp, JSON.stringify(cfg, null, 2));
}

function writeContainerJson(folder: string, agId: string, name: string, mounts: Spec['mounts']): void {
  const cjPath = path.join(process.cwd(), 'groups', folder, 'container.json');
  const cfg = {
    packages: { apt: ['poppler-utils', 'python3-pip'], npm: [] as string[] },
    additionalMounts: mounts ?? [docsMount],
    skills: 'all',
    groupName: name,
    assistantName: name,
    agentGroupId: agId,
  };
  fs.mkdirSync(path.dirname(cjPath), { recursive: true });
  fs.writeFileSync(cjPath, JSON.stringify(cfg, null, 2));
}

async function main(): Promise<void> {
  const db = initDb(path.join(DATA_DIR, 'v2.db'));
  runMigrations(db);
  upsertUser({ id: OWNER, kind: 'telegram', display_name: 'Shakhruz Ashot Ashirov', created_at: NOW });

  for (const s of SPECS) {
    // 1. agent group
    let ag = getAgentGroupByFolder(s.folder);
    if (!ag) {
      const id = gid('ag');
      createAgentGroup({ id, name: s.name, folder: s.folder, agent_provider: null, created_at: NOW });
      ag = getAgentGroupByFolder(s.folder)!;
      console.log(`+ agent group ${ag.id} (${s.folder})`);
    } else {
      console.log(`= agent group exists ${ag.id} (${s.folder})`);
    }
    // 2. filesystem + persona
    initGroupFilesystem(ag, { instructions: s.persona });
    // 3. Haiku base + container.json
    setHaikuModel(s.folder);
    writeContainerJson(s.folder, ag.id, s.name, s.mounts);
    // 4. owner access for this group
    addMember({ user_id: OWNER, agent_group_id: ag.id, added_by: null, added_at: NOW });
    // 5. re-wire the telegram group: drop existing wirings, set public, wire to specialist
    const mg = getMessagingGroupByPlatform('telegram', s.platformId);
    if (!mg) { console.log(`! messaging group not found for ${s.platformId} — пропуск привязки`); continue; }
    getDb().prepare('DELETE FROM messaging_group_agents WHERE messaging_group_id = ?').run(mg.id);
    getDb().prepare("UPDATE messaging_groups SET unknown_sender_policy='public', is_group=1 WHERE id = ?").run(mg.id);
    createMessagingGroupAgent({
      id: gid('mga'), messaging_group_id: mg.id, agent_group_id: ag.id,
      engage_mode: 'pattern', engage_pattern: '.', sender_scope: 'all',
      ignored_message_policy: 'drop', session_mode: 'shared', priority: 0, created_at: NOW,
    });
    console.log(`  wired ${s.platformId} -> ${ag.id} (public/pattern/all, Haiku)`);
  }

  // глобальный owner-грант (если ещё нет)
  if (!getUserRoles(OWNER).some((r) => r.role === 'owner' && r.agent_group_id === null)) {
    grantRole({ user_id: OWNER, role: 'owner', agent_group_id: null, granted_by: null, granted_at: NOW });
  }
  console.log('\nГотово: 6 специалистов созданы и привязаны.');
}

main().catch((e) => { console.error(e instanceof Error ? e.stack : e); process.exit(1); });

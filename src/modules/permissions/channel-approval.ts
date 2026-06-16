/**
 * Unknown-channel registration flow.
 *
 * When the router hits an unwired messaging group AND the message was
 * addressed to the bot (SDK-confirmed mention or DM), it calls
 * `requestChannelApproval` instead of silently dropping. The flow:
 *
 *   1. Pick the target agent group we'd wire to (MVP: first by name).
 *      Multi-agent picker is a follow-up — see ACTION-ITEMS.
 *   2. Pick an eligible approver (owner / admin) and a reachable DM for
 *      them, reusing the same primitives the sender-approval flow uses.
 *   3. Deliver an Approve / Ignore card that names the target agent
 *      explicitly so the owner knows what they're wiring to.
 *   4. Record a `pending_channel_approvals` row holding the original event
 *      so it can be re-routed on approve.
 *
 * On approve (handler in index.ts):
 *   - Create `messaging_group_agents` with MVP defaults
 *     (mention-sticky for groups / pattern='.' for DMs,
 *      sender_scope='known', ignored_message_policy='accumulate')
 *   - Add the triggering sender to `agent_group_members` so sender_scope
 *     doesn't bounce the replayed message into a sender-approval cascade
 *   - Delete the pending row, replay the original event
 *
 * On ignore:
 *   - Set `messaging_groups.denied_at = now()` so the router stops
 *     escalating on this channel until an admin explicitly re-wires
 *   - Delete the pending row
 *
 * Dedup: `pending_channel_approvals` PK on messaging_group_id. Second
 * mention while pending silently dropped.
 *
 * Failure modes (log + no row, so a future attempt can try again):
 *   - No agent groups exist (install never set up a first agent).
 *   - No eligible approver in user_roles (no owner yet).
 *   - Approver has no reachable DM.
 *   - Delivery adapter missing.
 */
import { normalizeOptions, type RawOption } from '../../channels/ask-question.js';
import { getAllAgentGroups } from '../../db/agent-groups.js';
import { getMessagingGroup } from '../../db/messaging-groups.js';
import { getDeliveryAdapter } from '../../delivery.js';
import { log } from '../../log.js';
import type { InboundEvent } from '../../channels/adapter.js';
import { pickApprovalDelivery, pickApprover } from '../approvals/primitive.js';
import { createPendingChannelApproval, hasInFlightChannelApproval } from './db/pending-channel-approvals.js';

const APPROVAL_OPTIONS: RawOption[] = [
  { label: '✅ Подключить', selectedLabel: '✅ Подключён', value: 'approve' },
  // Reject WITH a notice to the requester (+ "contact admin" button). Distinct
  // from Ignore, which silently drops the channel with no message back.
  { label: '🚫 Отказать', selectedLabel: '🚫 Отказано', value: 'reject_notify' },
  { label: '🙈 Игнорировать', selectedLabel: '🙈 Игнор', value: 'reject' },
];

export interface RequestChannelApprovalInput {
  messagingGroupId: string;
  event: InboundEvent;
}

export interface SenderDescription {
  name?: string;
  username?: string;
  rawId?: string;
}

/**
 * Pull the human-facing identity of whoever triggered the approval out of the
 * stored event. Mirrors the field-precedence in extractAndUpsertUser
 * (chat-sdk nests author info; legacy adapters use top-level senderId/sender).
 */
export function describeSender(event: InboundEvent): SenderDescription {
  let c: Record<string, unknown>;
  try {
    c = JSON.parse(event.message.content) as Record<string, unknown>;
  } catch {
    return {};
  }
  const author = typeof c.author === 'object' && c.author !== null ? (c.author as Record<string, unknown>) : undefined;
  const str = (v: unknown): string | undefined => (typeof v === 'string' && v.trim() ? v.trim() : undefined);
  const name = str(c.senderName) ?? str(author?.fullName) ?? str(author?.userName);
  const username = str(author?.userName);
  const rawHandle = str(c.senderId) ?? str(author?.userId) ?? str(c.sender);
  const rawId = rawHandle?.includes(':') ? rawHandle.split(':').pop() : rawHandle;
  return { name, username, rawId };
}

/** Tappable link to open a chat with the sender, where the platform supports
 * one. Telegram: public @username → t.me link (auto-linked in the card). A
 * bare numeric id has no reliable public deep link, so we omit it (the id is
 * shown separately). */
export function contactUrl(channelType: string, who: SenderDescription): string | undefined {
  if (channelType === 'telegram' && who.username) return `https://t.me/${who.username}`;
  return undefined;
}

export async function requestChannelApproval(input: RequestChannelApprovalInput): Promise<void> {
  const { messagingGroupId, event } = input;

  // In-flight dedup: don't spam the owner if the same unwired channel
  // gets more mentions / DMs while a card is already pending.
  if (hasInFlightChannelApproval(messagingGroupId)) {
    log.debug('Channel registration already in flight — dropping retry', {
      messagingGroupId,
    });
    return;
  }

  // MVP: pick the first agent group by name. Multi-agent systems will get
  // a richer card later (user picks the target from a list).
  const agentGroups = getAllAgentGroups();
  if (agentGroups.length === 0) {
    log.warn('Channel registration skipped — no agent groups configured. Run /init-first-agent.', {
      messagingGroupId,
    });
    return;
  }
  const target = agentGroups[0];

  // pickApprover takes the target agent group's id — gets scoped admins +
  // global admins + owners. For fresh installs with only an owner, the
  // owner is returned.
  const approvers = pickApprover(target.id);
  if (approvers.length === 0) {
    log.warn('Channel registration skipped — no owner or admin configured', {
      messagingGroupId,
      targetAgentGroupId: target.id,
    });
    return;
  }

  const originMg = getMessagingGroup(messagingGroupId);
  const originChannelType = originMg?.channel_type ?? '';
  const delivery = await pickApprovalDelivery(approvers, originChannelType);
  if (!delivery) {
    log.warn('Channel registration skipped — no DM channel for any approver', {
      messagingGroupId,
      targetAgentGroupId: target.id,
    });
    return;
  }

  const originName = originMg?.name ?? originMg?.platform_id ?? 'an unfamiliar chat';
  const isGroup = originMg?.is_group === 1;

  // Identify WHO is asking so the approver can decide. A bare numeric id
  // (`telegram:1010970396`) is useless — surface the name, @username, a
  // tappable link to open the chat, and the raw id as a fallback.
  const who = describeSender(event);
  const whoLabel = [who.name, who.username ? `@${who.username}` : null].filter(Boolean).join(' · ') || originName;
  // Tappable contact link → a URL button on the card (instead of inline text)
  // where the platform gives us one; otherwise the id below is the fallback.
  const link = contactUrl(originChannelType, who);
  const urlButtons = link ? [{ label: '🔗 Открыть чат', url: link }] : undefined;
  const idLine = who.rawId ? `\nID: ${who.rawId}` : '';

  const title = isGroup ? '📣 Бота упомянули в новом чате' : '💬 Новый личный запрос';
  const question = isGroup
    ? `Вашего агента упомянул(а) ${whoLabel} в чате «${originName}» (${originChannelType}). Подключить к «${target.name}» и дать отвечать?${idLine}`
    : `${whoLabel} написал(а) в личку вашему агенту (${originChannelType}). Подключить к «${target.name}» и дать отвечать?${idLine}`;

  createPendingChannelApproval({
    messaging_group_id: messagingGroupId,
    agent_group_id: target.id,
    original_message: JSON.stringify(event),
    approver_user_id: delivery.userId,
    created_at: new Date().toISOString(),
  });

  const adapter = getDeliveryAdapter();
  if (!adapter) {
    log.error('Channel registration row created but no delivery adapter is wired', {
      messagingGroupId,
    });
    return;
  }

  try {
    await adapter.deliver(
      delivery.messagingGroup.channel_type,
      delivery.messagingGroup.platform_id,
      null,
      'chat-sdk',
      JSON.stringify({
        type: 'ask_question',
        // Use messaging_group_id as the questionId — it's unique per card
        // (PK on pending table dedups) and lets the response handler look
        // up the pending row directly without another index.
        questionId: messagingGroupId,
        title,
        question,
        options: normalizeOptions(APPROVAL_OPTIONS),
        ...(urlButtons ? { urlButtons } : {}),
      }),
    );
    log.info('Channel registration card delivered', {
      messagingGroupId,
      targetAgentGroupId: target.id,
      approver: delivery.userId,
    });

    // Let the requester know their message was forwarded for approval — so they
    // aren't left wondering at silence. Skip when the requester chat IS the
    // approver's DM (owner pinging their own bot) to avoid a duplicate ping.
    const sameAsApprover = originMg?.platform_id === delivery.messagingGroup.platform_id;
    if (originMg && !sameAsApprover) {
      try {
        await adapter.deliver(
          originChannelType,
          originMg.platform_id,
          null,
          'chat-sdk',
          JSON.stringify({
            text: '✅ Ваш запрос отправлен администратору на подтверждение. Как только его одобрят, я отвечу здесь.',
          }),
        );
      } catch (err) {
        // Non-fatal: the card (the load-bearing half) already went out.
        log.warn('Channel registration: requester notice delivery failed', {
          messagingGroupId,
          err,
        });
      }
    }
  } catch (err) {
    log.error('Channel registration card delivery failed', {
      messagingGroupId,
      err,
    });
  }
}

export const APPROVE_VALUE = 'approve';
export const REJECT_VALUE = 'reject';
/** Reject + notify the requester (with a "contact admin" button). */
export const REJECT_NOTIFY_VALUE = 'reject_notify';

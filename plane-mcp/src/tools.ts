/**
 * MCP tool definitions for the Plane API. Each tool maps 1-to-1 to a
 * thin wrapper in api.ts; this file just declares the schema + calls
 * api.ts.
 */
import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { CallToolRequestSchema, ListToolsRequestSchema } from "@modelcontextprotocol/sdk/types.js";
import * as api from "./api.js";

const TOOLS = [
  {
    name: "plane_list_projects",
    description:
      "List all projects in the workspace. Returns id, name, identifier (short code), counts. Use first to discover project IDs.",
    inputSchema: {
      type: "object",
      properties: {
        workspace_slug: {
          type: "string",
          description: "Workspace slug. Defaults to the server's configured workspace.",
        },
      },
    },
  },
  {
    name: "plane_list_states",
    description:
      "List workflow states (Backlog/Todo/In Progress/Done/Cancelled) for a project. Use to discover state_id values before plane_create_issue / plane_update_issue.",
    inputSchema: {
      type: "object",
      properties: {
        project_id: { type: "string", description: "Plane project UUID" },
        workspace_slug: { type: "string" },
      },
      required: ["project_id"],
    },
  },
  {
    name: "plane_list_issues",
    description:
      "List issues in a project. Optional filters: state_id, priority, assignee_id. Returns up to `limit` issues.",
    inputSchema: {
      type: "object",
      properties: {
        project_id: { type: "string", description: "Plane project UUID" },
        state_id: { type: "string", description: "Filter to issues in this state" },
        priority: { type: "string", enum: ["urgent", "high", "medium", "low", "none"] },
        assignee_id: { type: "string", description: "Filter to issues assigned to this user UUID" },
        limit: { type: "number", default: 50, description: "Max issues to return (1-100)" },
        workspace_slug: { type: "string" },
      },
      required: ["project_id"],
    },
  },
  {
    name: "plane_get_issue",
    description: "Get full details of a single issue by id.",
    inputSchema: {
      type: "object",
      properties: {
        project_id: { type: "string" },
        issue_id: { type: "string" },
        workspace_slug: { type: "string" },
      },
      required: ["project_id", "issue_id"],
    },
  },
  {
    name: "plane_create_issue",
    description:
      "Create a new issue in a project. Returns the created issue (with sequence_id). description_html accepts simple HTML (<p>, <strong>, <ul>/<li>, <a>). Use plane_list_states first to pick state_id; otherwise Plane uses project default (Backlog).",
    inputSchema: {
      type: "object",
      properties: {
        project_id: { type: "string" },
        name: { type: "string", description: "Issue title (1-200 chars)" },
        description_html: { type: "string", description: "Body in HTML (optional)" },
        priority: { type: "string", enum: ["urgent", "high", "medium", "low", "none"] },
        state_id: { type: "string", description: "State UUID (use plane_list_states to find)" },
        assignees: { type: "array", items: { type: "string" }, description: "User UUIDs" },
        labels: { type: "array", items: { type: "string" }, description: "Label UUIDs" },
        target_date: { type: "string", description: "Due date YYYY-MM-DD" },
        workspace_slug: { type: "string" },
      },
      required: ["project_id", "name"],
    },
  },
  {
    name: "plane_update_issue",
    description: "Partially update an issue. Pass only the fields to change.",
    inputSchema: {
      type: "object",
      properties: {
        project_id: { type: "string" },
        issue_id: { type: "string" },
        name: { type: "string" },
        description_html: { type: "string" },
        priority: { type: "string", enum: ["urgent", "high", "medium", "low", "none"] },
        state_id: { type: "string" },
        assignees: { type: "array", items: { type: "string" } },
        labels: { type: "array", items: { type: "string" } },
        target_date: { type: "string" },
        workspace_slug: { type: "string" },
      },
      required: ["project_id", "issue_id"],
    },
  },
  {
    name: "plane_add_comment",
    description: "Add a comment to an issue. comment_html accepts HTML similar to description.",
    inputSchema: {
      type: "object",
      properties: {
        project_id: { type: "string" },
        issue_id: { type: "string" },
        comment_html: { type: "string", description: "Comment body in HTML" },
        workspace_slug: { type: "string" },
      },
      required: ["project_id", "issue_id", "comment_html"],
    },
  },
  {
    name: "plane_list_members",
    description: "List workspace members (id, name, email, role). Useful to resolve assignee UUIDs. Role: 5=guest, 10=member, 15=admin.",
    inputSchema: {
      type: "object",
      properties: {
        workspace_slug: { type: "string" },
      },
    },
  },
  {
    name: "plane_resolve_telegram_user",
    description:
      "Resolve a Telegram user_id to the corresponding Plane workspace Member (the user's Plane uuid, name, role). The Telegram-login provider stores Plane users with synthetic email 'tg-{telegram_id}@cprmedia.local'; this tool looks that up. Returns null when the Telegram user has never signed into Plane (caller should prompt them to log in). CRITICAL: this is the FIRST thing to call before any per-user scoped action — never assume a Plane user_id without resolving from Telegram first.",
    inputSchema: {
      type: "object",
      properties: {
        telegram_user_id: { type: "string", description: "Telegram user id as a string (e.g. '33823108')" },
        workspace_slug: { type: "string" },
      },
      required: ["telegram_user_id"],
    },
  },
  {
    name: "plane_my_projects",
    description:
      "List the projects a specific workspace Member belongs to. Pass the Plane member uuid (from plane_resolve_telegram_user or plane_list_members). Iterates project membership — slower than plane_list_projects but correctly scopes results. Use this when responding to «мои проекты» from a non-admin user.",
    inputSchema: {
      type: "object",
      properties: {
        member_id: { type: "string", description: "Plane member uuid" },
        workspace_slug: { type: "string" },
      },
      required: ["member_id"],
    },
  },
];

function ok(value: unknown) {
  return { content: [{ type: "text", text: JSON.stringify(value, null, 2) }] };
}

function err(message: string) {
  return { content: [{ type: "text", text: `error: ${message}` }], isError: true };
}

export function registerTools(server: Server): void {
  server.setRequestHandler(ListToolsRequestSchema, async () => ({ tools: TOOLS }));

  server.setRequestHandler(CallToolRequestSchema, async (req) => {
    const name = req.params.name;
    const args = (req.params.arguments ?? {}) as Record<string, unknown>;
    try {
      switch (name) {
        case "plane_list_projects":
          return ok(await api.listProjects(args.workspace_slug as string));
        case "plane_list_states":
          return ok(
            await api.listStates(args.project_id as string, args.workspace_slug as string),
          );
        case "plane_list_issues":
          return ok(
            await api.listIssues(
              args.project_id as string,
              {
                state_id: args.state_id as string | undefined,
                priority: args.priority as string | undefined,
                assignee_id: args.assignee_id as string | undefined,
                limit: args.limit as number | undefined,
              },
              args.workspace_slug as string,
            ),
          );
        case "plane_get_issue":
          return ok(
            await api.getIssue(
              args.project_id as string,
              args.issue_id as string,
              args.workspace_slug as string,
            ),
          );
        case "plane_create_issue":
          return ok(
            await api.createIssue(
              args.project_id as string,
              {
                name: args.name as string,
                description_html: args.description_html as string | undefined,
                priority: args.priority as api.CreateIssuePayload["priority"],
                state_id: args.state_id as string | undefined,
                assignees: args.assignees as string[] | undefined,
                labels: args.labels as string[] | undefined,
                target_date: args.target_date as string | undefined,
              },
              args.workspace_slug as string,
            ),
          );
        case "plane_update_issue":
          return ok(
            await api.updateIssue(
              args.project_id as string,
              args.issue_id as string,
              {
                name: args.name as string | undefined,
                description_html: args.description_html as string | undefined,
                priority: args.priority as api.CreateIssuePayload["priority"],
                state_id: args.state_id as string | undefined,
                assignees: args.assignees as string[] | undefined,
                labels: args.labels as string[] | undefined,
                target_date: args.target_date as string | undefined,
              },
              args.workspace_slug as string,
            ),
          );
        case "plane_add_comment":
          return ok(
            await api.addComment(
              args.project_id as string,
              args.issue_id as string,
              args.comment_html as string,
              args.workspace_slug as string,
            ),
          );
        case "plane_list_members":
          return ok(await api.listMembers(args.workspace_slug as string));
        case "plane_resolve_telegram_user":
          return ok(
            await api.findMemberByTelegramId(
              args.telegram_user_id as string,
              args.workspace_slug as string,
            ),
          );
        case "plane_my_projects":
          return ok(
            await api.listProjectsForMember(
              args.member_id as string,
              args.workspace_slug as string,
            ),
          );
        default:
          return err(`unknown tool: ${name}`);
      }
    } catch (e) {
      return err(e instanceof Error ? e.message : String(e));
    }
  });
}

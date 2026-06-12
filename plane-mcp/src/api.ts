/**
 * Plane HTTP API wrapper. One client per server; tools call into it.
 *
 * Plane Community public API authenticates via `X-Api-Key: plane_api_…`.
 * Endpoints are workspace-scoped: `/api/v1/workspaces/{slug}/projects/…`.
 *
 * Keep this thin — the goal is to mirror the REST calls 1:1, not to
 * model the whole Plane data graph. Tools layer can compose if needed.
 */
const baseUrl = (process.env.PLANE_BASE_URL || "").replace(/\/+$/, "");
const apiKey = process.env.PLANE_API_KEY || "";
const defaultSlug = process.env.PLANE_WORKSPACE_SLUG || "";

if (!baseUrl) throw new Error("PLANE_BASE_URL not set in env");
if (!apiKey) throw new Error("PLANE_API_KEY not set in env");
if (!defaultSlug) throw new Error("PLANE_WORKSPACE_SLUG not set in env (e.g. 'cpr-ai-lab')");

const headers = (extra: Record<string, string> = {}): Record<string, string> => ({
  "X-Api-Key": apiKey,
  "Content-Type": "application/json",
  ...extra,
});

interface PageEnvelope<T> {
  total_count?: number;
  results?: T[];
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const url = `${baseUrl}/api/v1${path}`;
  const res = await fetch(url, {
    ...init,
    headers: { ...headers(), ...((init.headers as Record<string, string>) || {}) },
  });
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new Error(`Plane API ${init.method ?? "GET"} ${path} → ${res.status}: ${body.slice(0, 300)}`);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

function ws(slug?: string): string {
  return slug && slug.length > 0 ? slug : defaultSlug;
}

export interface Project {
  id: string;
  name: string;
  identifier: string;
  description?: string;
  cover_image_url?: string;
  total_members?: number;
  total_cycles?: number;
  total_modules?: number;
  archived_at?: string | null;
}

export interface State {
  id: string;
  name: string;
  group: "backlog" | "unstarted" | "started" | "completed" | "cancelled";
  color?: string;
  sequence?: number;
  default?: boolean;
}

export interface Issue {
  id: string;
  name: string;
  description_html?: string;
  description_stripped?: string;
  sequence_id?: number;
  priority?: "urgent" | "high" | "medium" | "low" | "none";
  state?: string;
  state_id?: string;
  assignees?: string[];
  labels?: string[];
  created_at?: string;
  updated_at?: string;
  start_date?: string | null;
  target_date?: string | null;
}

export interface Member {
  id: string;
  first_name: string;
  last_name: string;
  email: string;
  display_name: string;
  role: number;
}

export async function listProjects(slug?: string): Promise<Project[]> {
  const data = await request<PageEnvelope<Project>>(`/workspaces/${ws(slug)}/projects/`);
  return data.results ?? [];
}

export async function getProject(projectId: string, slug?: string): Promise<Project> {
  return request<Project>(`/workspaces/${ws(slug)}/projects/${projectId}/`);
}

export async function listStates(projectId: string, slug?: string): Promise<State[]> {
  const data = await request<PageEnvelope<State>>(`/workspaces/${ws(slug)}/projects/${projectId}/states/`);
  return data.results ?? [];
}

export async function listIssues(
  projectId: string,
  params: { state_id?: string; priority?: string; assignee_id?: string; limit?: number } = {},
  slug?: string,
): Promise<Issue[]> {
  const q = new URLSearchParams();
  if (params.state_id) q.set("state", params.state_id);
  if (params.priority) q.set("priority", params.priority);
  if (params.assignee_id) q.set("assignees", params.assignee_id);
  if (params.limit) q.set("per_page", String(Math.min(params.limit, 100)));
  const qs = q.toString();
  const data = await request<PageEnvelope<Issue>>(
    `/workspaces/${ws(slug)}/projects/${projectId}/issues/${qs ? "?" + qs : ""}`,
  );
  return data.results ?? [];
}

export async function getIssue(projectId: string, issueId: string, slug?: string): Promise<Issue> {
  return request<Issue>(`/workspaces/${ws(slug)}/projects/${projectId}/issues/${issueId}/`);
}

export interface CreateIssuePayload {
  name: string;
  description_html?: string;
  priority?: "urgent" | "high" | "medium" | "low" | "none";
  state_id?: string;
  assignees?: string[];
  labels?: string[];
  parent?: string;
  target_date?: string;
}
export async function createIssue(
  projectId: string,
  payload: CreateIssuePayload,
  slug?: string,
): Promise<Issue> {
  return request<Issue>(`/workspaces/${ws(slug)}/projects/${projectId}/issues/`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateIssue(
  projectId: string,
  issueId: string,
  payload: Partial<CreateIssuePayload>,
  slug?: string,
): Promise<Issue> {
  return request<Issue>(`/workspaces/${ws(slug)}/projects/${projectId}/issues/${issueId}/`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function addComment(
  projectId: string,
  issueId: string,
  commentHtml: string,
  slug?: string,
): Promise<unknown> {
  return request(
    `/workspaces/${ws(slug)}/projects/${projectId}/issues/${issueId}/comments/`,
    { method: "POST", body: JSON.stringify({ comment_html: commentHtml }) },
  );
}

export async function listMembers(slug?: string): Promise<Member[]> {
  const data = await request<Member[]>(`/workspaces/${ws(slug)}/members/`);
  return Array.isArray(data) ? data : ((data as unknown as PageEnvelope<Member>).results ?? []);
}

/**
 * Find the Plane workspace member that corresponds to a Telegram user id.
 *
 * The Telegram-login provider creates Plane users with synthetic email
 * `tg-{telegram_id}@cprmedia.local` (see
 * `external/plane/apps/api/plane/authentication/provider/oauth/telegram.py`).
 * We look the member up by that exact email shape.
 *
 * Returns null if no match — caller should treat that as "this Telegram user
 * has not signed into Plane yet, ask them to log in via plane.cprmedia.org".
 */
export async function findMemberByTelegramId(telegramId: string, slug?: string): Promise<Member | null> {
  const email = `tg-${telegramId}@cprmedia.local`;
  const members = await listMembers(slug);
  return members.find((m) => m.email?.toLowerCase() === email.toLowerCase()) ?? null;
}

export interface ProjectMember { id: string; member: string; role: number }

/** Members of a single project (subset of workspace members). */
export async function listProjectMembers(projectId: string, slug?: string): Promise<ProjectMember[]> {
  const data = await request<ProjectMember[] | PageEnvelope<ProjectMember>>(
    `/workspaces/${ws(slug)}/projects/${projectId}/members/`,
  );
  return Array.isArray(data) ? data : (data.results ?? []);
}

/** Convenience: filter the workspace projects down to those the given member belongs to. */
export async function listProjectsForMember(memberId: string, slug?: string): Promise<Project[]> {
  const projects = await listProjects(slug);
  const out: Project[] = [];
  for (const p of projects) {
    try {
      const members = await listProjectMembers(p.id, slug);
      if (members.some((m) => m.member === memberId)) out.push(p);
    } catch {
      // Skip projects whose membership we can't read — better to under-
      // report than over-report.
    }
  }
  return out;
}

export const config = { baseUrl, defaultSlug };

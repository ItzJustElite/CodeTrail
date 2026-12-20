import type {
  AnalyzeResponse,
  ExplainResponse,
  GraphFullResponse,
  GraphSummaryResponse,
  IngestResponse,
  ImpactResponse,
  NodesResponse,
  RepoProfile,
  SourceResponse,
  TestsResponse,
} from "./types";

const API_BASE = (import.meta.env.VITE_API_BASE as string | undefined)?.replace(/\/$/, "") || "http://127.0.0.1:8000";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
    ...init,
  });

  const text = await res.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }

  if (!res.ok) {
    const detail =
      typeof data === "object" && data !== null && "detail" in data
        ? String((data as { detail?: unknown }).detail)
        : typeof data === "string"
          ? data
          : `Request failed (${res.status})`;
    throw new Error(detail);
  }
  return data as T;
}

export function getApiBase(): string {
  return API_BASE;
}

export function analyze(path: string): Promise<AnalyzeResponse> {
  return request<AnalyzeResponse>("/analyze", {
    method: "POST",
    body: JSON.stringify({ path }),
  });
}

export function ingest(source: string): Promise<IngestResponse> {
  return request<IngestResponse>("/ingest", {
    method: "POST",
    body: JSON.stringify({ source }),
  });
}

export function getGraph(path: string): Promise<GraphSummaryResponse> {
  const params = new URLSearchParams({ path });
  return request<GraphSummaryResponse>(`/graph?${params.toString()}`);
}

export function getGraphFull(path: string): Promise<GraphFullResponse> {
  const params = new URLSearchParams({ path, full: "true" });
  return request<GraphFullResponse>(`/graph?${params.toString()}`);
}

export function getProfile(path: string): Promise<{ root: string; source: string; profile: RepoProfile }> {
  const params = new URLSearchParams({ path });
  return request<{ root: string; source: string; profile: RepoProfile }>(`/profile?${params.toString()}`);
}

export function getNodes(args: {
  path: string;
  q?: string;
  type?: string;
  limit?: number;
}): Promise<NodesResponse> {
  const params = new URLSearchParams({ path: args.path });
  if (args.q) params.set("q", args.q);
  if (args.type) params.set("type", args.type);
  if (args.limit) params.set("limit", String(args.limit));
  return request<NodesResponse>(`/nodes?${params.toString()}`);
}

export function getImpact(path: string, target: string): Promise<ImpactResponse> {
  const params = new URLSearchParams({ path, target });
  return request<ImpactResponse>(`/impact?${params.toString()}`);
}

export function getTests(path: string, target: string, includeAffected = true): Promise<TestsResponse> {
  const params = new URLSearchParams({ path, target, include_affected: String(includeAffected) });
  return request<TestsResponse>(`/tests?${params.toString()}`);
}

export function getSource(args: {
  path: string;
  file: string;
  lineStart?: number;
  lineEnd?: number;
}): Promise<SourceResponse> {
  const params = new URLSearchParams({ path: args.path, file: args.file });
  if (args.lineStart) params.set("line_start", String(args.lineStart));
  if (args.lineEnd) params.set("line_end", String(args.lineEnd));
  return request<SourceResponse>(`/source?${params.toString()}`);
}

export function explain(args: {
  path: string;
  symbol: string;
  question?: string;
  evidenceOnly?: boolean;
}): Promise<ExplainResponse> {
  return request<ExplainResponse>("/explain", {
    method: "POST",
    body: JSON.stringify({
      path: args.path,
      symbol: args.symbol,
      question: args.question || null,
      evidence_only: Boolean(args.evidenceOnly),
    }),
  });
}

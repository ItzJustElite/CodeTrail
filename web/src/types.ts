export type EvidenceType = "static" | "inferred" | "runtime";
export type NodeType = "file" | "module" | "class" | "function" | "endpoint" | "test";
export type EdgeType = "imports" | "calls" | "inherits" | "composes" | "handles" | "tests";
export type ImpactTier = "direct" | "transitive" | "potential";

export type NodeModel = {
  id: string;
  type: NodeType;
  name: string;
  file: string;
  line_start: number;
  line_end: number;
  language: string;
  metadata?: Record<string, unknown>;
};

export type EdgeModel = {
  source: string;
  target: string;
  type: EdgeType;
  evidence: EvidenceType;
  confidence: number;
  file: string;
  line: number;
  reason: string;
};

export type UnresolvedMarker = {
  node: string;
  file: string;
  line: number;
  reason: string;
};

export type GraphStats = {
  node_count: number;
  edge_count: number;
  unresolved_count: number;
  error_count: number;
};

export type RepoProfile = {
  languages?: string[];
  frameworks?: string[];
  entrypoints?: string[];
  modules?: string[] | number;
};

export type AnalyzeResponse = {
  root: string;
  files_scanned: number;
  nodes: NodeModel[];
  edges: EdgeModel[];
  unresolved: UnresolvedMarker[];
  errors: Array<{ file: string; error: string; line?: string }>;
  stats: GraphStats;
  profile?: RepoProfile;
};

export type IngestResponse = {
  source: string;
  root: string;
  kind: "local" | "zip" | "github";
};

export type GraphSummaryResponse = {
  root?: string;
  stats: GraphStats;
  files_scanned?: number;
  errors?: Array<{ file: string; error: string; line?: string }>;
  profile?: RepoProfile;
};

export type GraphFullResponse = {
  root?: string;
  files_scanned?: number;
  nodes: NodeModel[];
  edges: EdgeModel[];
  unresolved?: UnresolvedMarker[];
  errors?: Array<{ file: string; error: string; line?: string }>;
  stats: GraphStats;
  profile?: RepoProfile;
};

export type NodesResponse = {
  total: number;
  items: NodeModel[];
};

export type ImpactAffected = {
  node_id: string;
  tier: ImpactTier;
  path: string[];
  evidence_path: EvidenceType[];
};

export type ImpactTestRef = {
  node_id: string;
  link_type: string;
  evidence: EvidenceType;
};

export type ImpactResult = {
  target: string;
  affected: ImpactAffected[];
  tests: ImpactTestRef[];
  untested: string[];
  review: UnresolvedMarker[];
};

export type ImpactResponse = {
  target: NodeModel;
  impact: ImpactResult;
};

export type TestsResponse = {
  target: NodeModel;
  include_affected: boolean;
  tests: ImpactTestRef[];
};

export type SourceResponse = {
  root: string;
  file: string;
  line_start: number;
  line_end: number;
  total_lines: number;
  lines: Array<{ line: number; text: string }>;
};

export type ExplainResponse = {
  target: NodeModel;
  question?: string;
  evidence: string;
  answer?: string;
};

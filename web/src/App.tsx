import { useEffect, useMemo, useRef, useState, type FormEvent, type MouseEvent } from "react";
import { Background, Controls, Handle, MarkerType, Position, ReactFlow, type Edge as FlowEdge, type Node as FlowNode, type NodeProps } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { analyze, explain, getGraph, getGraphFull, getImpact, getNodes, getSource, getTests, ingest } from "./api";
import type {
  EdgeModel,
  GraphFullResponse,
  GraphSummaryResponse,
  ImpactResponse,
  NodeModel,
  RepoProfile,
  SourceResponse,
  TestsResponse,
} from "./types";

type LoadState = "idle" | "loading" | "ready" | "error";

type GraphNodeData = {
  label: string;
  file: string;
  kind: NodeModel["type"];
  role: "selected" | "caller" | "callee";
};

const DEFAULT_PATH = ".";
const EDGE_COLORS: Record<EdgeModel["evidence"], string> = {
  static: "var(--ct-evidence-static)",
  inferred: "var(--ct-evidence-inferred)",
  runtime: "var(--ct-evidence-runtime)",
};

function shortId(id: string): string {
  const parts = id.split("::");
  return parts.length > 1 ? parts.slice(1).join("::") : id;
}
function compactPath(file: string): string {
  const parts = file.replace(/\\/g, "/").split("/");
  return parts.length > 2 ? parts.slice(-2).join("/") : file;
}
function graphRoleLabel(role: GraphNodeData["role"]): string {
  if (role === "selected") return "you chose";
  if (role === "caller") return "uses this";
  return "this uses";
}
function nodeTypeLabel(type: NodeModel["type"]): string {
  if (type === "endpoint") return "route";
  if (type === "module") return "package";
  return type;
}
function codeRoleLabel(role: unknown): string {
  if (role === "vendor") return "third-party";
  if (role === "generated") return "generated";
  if (role === "config") return "settings";
  if (role === "doc") return "docs";
  return "";
}
function evidenceLabel(evidence: EdgeModel["evidence"]): string {
  if (evidence === "static") return "Found in code";
  if (evidence === "inferred") return "Possible link";
  return "Seen while running";
}
function evidencePathLabel(evidence: string[]): string {
  if (evidence.includes("inferred")) return "Possible link";
  if (evidence.includes("runtime")) return "Seen while running";
  return "Found in code";
}
function relationshipLabel(linkType: string): string {
  if (linkType === "calls") return "calls this";
  if (linkType === "imports") return "uses this file";
  if (linkType === "name_convention") return "name looks similar";
  return "connected to this";
}
function edgeTypeLabel(type: EdgeModel["type"]): string {
  if (type === "calls") return "calls";
  if (type === "imports") return "uses";
  if (type === "inherits") return "extends";
  if (type === "composes") return "contains";
  if (type === "handles") return "handles";
  return "tests";
}
function reviewMessage(reason: string): string {
  const name = reason.match(/'([^']+)'/)?.[1];
  if (reason.includes("dynamic attribute lookup")) {
    return name
      ? `This code looks up "${name}" by name, so check where it leads.`
      : "This code looks something up by name, so check where it leads.";
  }
  if (reason.includes("unresolved") && name) {
    return `This code refers to "${name}", but CodeTrail couldn't find where it is defined.`;
  }
  if (reason.includes("ambiguous local target")) {
    return name
      ? `More than one piece of code is named "${name}". Check which one is used.`
      : "More than one match was found. Check which piece of code is used.";
  }
  if (reason.startsWith("inferred")) return "This may be a connection. Check the code before relying on it.";
  if (reason.includes("dynamic or unresolvable call")) {
    return "This code calls something CodeTrail couldn't identify.";
  }
  return reason;
}
function profileList(value: string[] | undefined): string {
  if (Array.isArray(value) && value.length > 0) return value.join(", ");
  return "Not found";
}
function moduleCount(profile: RepoProfile | undefined): string {
  if (!profile) return "Not found";
  const v = profile.modules as unknown;
  if (typeof v === "number") return String(v);
  if (Array.isArray(v)) return String(v.length);
  return "0";
}

function SymbolNode({ data, selected }: NodeProps<FlowNode<GraphNodeData>>) {
  return (
    <div className={`graph-node graph-node--${data.role}${selected ? " graph-node--selected" : ""}`}>
      <Handle type="target" position={Position.Left} className="graph-handle" />
      <div className="graph-node__top">
        <span className="graph-node__kind">{nodeTypeLabel(data.kind)}</span>
        <span className="graph-node__role">{graphRoleLabel(data.role)}</span>
      </div>
      <div className="graph-node__name" title={data.label}>{data.label}</div>
      <div className="graph-node__file" title={data.file}>{compactPath(data.file)}</div>
      <Handle type="source" position={Position.Right} className="graph-handle" />
    </div>
  );
}
const nodeTypes = { symbol: SymbolNode };

function buildNeighborhood(selectedId: string, graph: GraphFullResponse): { nodes: FlowNode<GraphNodeData>[]; edges: FlowEdge[]; totalRelated: number } {
  const nodeById = new Map(graph.nodes.map((n) => [n.id, n]));
  const selected = nodeById.get(selectedId);
  if (!selected) return { nodes: [], edges: [], totalRelated: 0 };
  const relatedEdges = graph.edges.filter((e) => e.source === selectedId || e.target === selectedId);
  const callers = new Set<string>();
  const callees = new Set<string>();
  for (const edge of relatedEdges) {
    if (edge.target === selectedId && edge.source !== selectedId) callers.add(edge.source);
    if (edge.source === selectedId && edge.target !== selectedId) callees.add(edge.target);
  }
  const callerIds = Array.from(callers).slice(0, 6);
  const calleeIds = Array.from(callees).filter((id) => !callers.has(id)).slice(0, 6);
  const included = new Set<string>([selectedId, ...callerIds, ...calleeIds]);

  const nodes: FlowNode<GraphNodeData>[] = [];
  const yStep = 96;
  const placeColumn = (ids: string[], x: number, role: GraphNodeData["role"]) => {
    const startY = -((ids.length - 1) * yStep) / 2;
    ids.forEach((id, index) => {
      const node = nodeById.get(id);
      if (!node) return;
      nodes.push({
        id,
        type: "symbol",
        position: { x, y: startY + index * yStep },
        data: { label: node.name, file: node.file, kind: node.type, role },
        selected: id === selectedId,
      });
    });
  };

  placeColumn(callerIds, 0, "caller");
  nodes.push({
    id: selectedId,
    type: "symbol",
    position: { x: 320, y: 0 },
    data: { label: selected.name, file: selected.file, kind: selected.type, role: "selected" },
    selected: true,
  });
  placeColumn(calleeIds, 640, "callee");

  const edges: FlowEdge[] = relatedEdges
    .filter((e) => included.has(e.source) && included.has(e.target))
    .slice(0, 24)
    .map((edge, index) => {
      const color = EDGE_COLORS[edge.evidence];
      const dash = edge.evidence === "inferred" ? "7 5" : edge.evidence === "runtime" ? "2 5" : undefined;
      return {
        id: `${edge.source}-${edge.type}-${edge.target}-${index}`,
        source: edge.source,
        target: edge.target,
        label: edgeTypeLabel(edge.type),
        markerEnd: { type: MarkerType.ArrowClosed, color, width: 16, height: 16 },
        style: {
          stroke: color,
          strokeWidth: edge.source === selectedId || edge.target === selectedId ? 1.8 : 1.2,
          strokeDasharray: dash,
        },
        labelStyle: { fill: "var(--ct-text-muted)", fontSize: 10, fontFamily: "var(--ct-font-mono)" },
        labelBgStyle: { fill: "var(--ct-surface)", fillOpacity: 0.92 },
        labelBgPadding: [4, 2],
        labelBgBorderRadius: 3,
      };
    });

  return { nodes, edges, totalRelated: relatedEdges.length };
}

export default function App() {
  const [repoPath, setRepoPath] = useState(DEFAULT_PATH);
  const [menuOpen, setMenuOpen] = useState(false);
  const [theme, setTheme] = useState<"light" | "dark">(() => (localStorage.getItem("codetrail-theme") as "light" | "dark") || "light");
  useEffect(() => { document.documentElement.setAttribute("data-theme", theme); localStorage.setItem("codetrail-theme", theme); }, [theme]);

  const [graph, setGraph] = useState<GraphSummaryResponse | null>(null);
  const [fullGraph, setFullGraph] = useState<GraphFullResponse | null>(null);
  const [nodes, setNodes] = useState<NodeModel[]>([]);
  const [nodesTotal, setNodesTotal] = useState(0);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [impact, setImpact] = useState<ImpactResponse | null>(null);
  const [tests, setTests] = useState<TestsResponse | null>(null);
  const [source, setSource] = useState<SourceResponse | null>(null);
  const [question, setQuestion] = useState("What does this do, and what uses it?");
  const [answer, setAnswer] = useState("");
  const [evidence, setEvidence] = useState("");
  const [pathInput, setPathInput] = useState(DEFAULT_PATH);
  const [query, setQuery] = useState("");
  const [typeFilter, setTypeFilter] = useState("");
  const [analyzeState, setAnalyzeState] = useState<LoadState>("idle");
  const [nodesState, setNodesState] = useState<LoadState>("idle");
  const [graphState, setGraphState] = useState<LoadState>("idle");
  const [detailState, setDetailState] = useState<LoadState>("idle");
  const [explainState, setExplainState] = useState<LoadState>("idle");
  const [error, setError] = useState<string | null>(null);
  const [graphError, setGraphError] = useState<string | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [explainError, setExplainError] = useState<string | null>(null);
  const rootRef = useRef<HTMLDivElement | null>(null);

  const selectedNode = useMemo(
    () => nodes.find((n) => n.id === selectedId) ?? fullGraph?.nodes.find((n) => n.id === selectedId) ?? impact?.target ?? null,
    [nodes, fullGraph, selectedId, impact],
  );
  const neighborhood = useMemo(() => {
    if (!fullGraph || !selectedId) return { nodes: [], edges: [], totalRelated: 0 };
    return buildNeighborhood(selectedId, fullGraph);
  }, [fullGraph, selectedId]);

  async function refreshGraphAndNodes(targetPath: string, preferredSelection?: string | null) {
    setNodesState("loading"); setGraphState("loading"); setGraphError(null);
    try {
      const [graphRes, fullGraphRes, nodesRes] = await Promise.all([
        getGraph(targetPath), getGraphFull(targetPath),
        getNodes({ path: targetPath, q: query.trim() || undefined, type: typeFilter || undefined, limit: 200 }),
      ]);
      setGraph(graphRes); setFullGraph(fullGraphRes); setNodes(nodesRes.items); setNodesTotal(nodesRes.total);
      setNodesState("ready"); setGraphState("ready");
      const availableIds = new Set(fullGraphRes.nodes.map((n) => n.id));
      const preferredAvailable = preferredSelection && availableIds.has(preferredSelection) ? preferredSelection : null;
      const selectedAvailable = selectedId && availableIds.has(selectedId) ? selectedId : null;
      const nextSelection = preferredAvailable || selectedAvailable || (nodesRes.items.find((n) => availableIds.has(n.id))?.id ?? null) || fullGraphRes.nodes[0]?.id || null;
      setSelectedId(nextSelection);
      if (!nextSelection) { setImpact(null); setTests(null); setSource(null); setAnswer(""); setEvidence(""); }
      return nextSelection;
    } catch (e) {
      const msg = e instanceof Error ? e.message : "Failed to load graph.";
      setNodesState("error"); setGraphState("error"); setError(msg); setGraphError(msg);
      return null;
    }
  }

  async function loadDetails(targetPath: string, nodeId: string) {
    setDetailState("loading"); setDetailError(null);
    try {
      const [impactRes, testsRes] = await Promise.all([getImpact(targetPath, nodeId), getTests(targetPath, nodeId, true)]);
      setImpact(impactRes); setTests(testsRes);
      const file = impactRes.target.file;
      const lineStart = Math.max(1, impactRes.target.line_start - 5);
      const lineEnd = impactRes.target.line_end + 20;
      const sourceRes = await getSource({ path: targetPath, file, lineStart, lineEnd });
      setSource(sourceRes); setDetailState("ready");
    } catch (e) {
      setDetailState("error"); setDetailError(e instanceof Error ? e.message : "Failed to load impact details.");
    }
  }

  useEffect(() => { void (async () => { setAnalyzeState("loading"); setError(null); const next = await refreshGraphAndNodes(DEFAULT_PATH); setAnalyzeState("ready"); if (next) await loadDetails(DEFAULT_PATH, next); })(); }, []);
  useEffect(() => { if (!repoPath) return; const handle = window.setTimeout(() => { void refreshGraphAndNodes(repoPath); }, 250); return () => window.clearTimeout(handle); }, [query, typeFilter]);
  useEffect(() => { if (!repoPath || !selectedId) return; void loadDetails(repoPath, selectedId); }, [selectedId]);

  async function onAnalyzeSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const source = pathInput.trim() || ".";
    setAnalyzeState("loading"); setError(null); setDetailError(null); setExplainError(null); setAnswer(""); setEvidence("");
    try {
      const ingested = await ingest(source);
      const nextPath = ingested.root;
      setRepoPath(nextPath);
      await analyze(nextPath);
      const next = await refreshGraphAndNodes(nextPath);
      setAnalyzeState("ready");
      if (next) await loadDetails(nextPath, next);
    } catch (err) { setAnalyzeState("error"); setError(err instanceof Error ? err.message : "Analyze failed."); }
  }

  async function onExplain(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!selectedNode) return;
    setExplainState("loading"); setExplainError(null);
    try {
      const res = await explain({ path: repoPath, symbol: selectedNode.id, question: question.trim() || undefined });
      setAnswer(res.answer || ""); setEvidence(res.evidence || ""); setExplainState("ready");
    } catch (err) { setExplainState("error"); setExplainError(err instanceof Error ? err.message : "Explain request failed."); }
  }
  async function onEvidenceOnly() {
    if (!selectedNode) return;
    setExplainState("loading"); setExplainError(null);
    try {
      const res = await explain({ path: repoPath, symbol: selectedNode.id, question: question.trim() || undefined, evidenceOnly: true });
      setAnswer(""); setEvidence(res.evidence || ""); setExplainState("ready");
    } catch (err) { setExplainState("error"); setExplainError(err instanceof Error ? err.message : "Evidence request failed."); }
  }
  function onGraphNodeClick(_event: MouseEvent, node: FlowNode) { inspectInSource(node.id); }
  function inspectInSource(nodeId: string) {
    setSelectedId(nodeId);
    document.getElementById("source")?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  const direct = impact?.impact.affected.filter((a) => a.tier === "direct") ?? [];
  const transitive = impact?.impact.affected.filter((a) => a.tier === "transitive") ?? [];
  const potential = impact?.impact.affected.filter((a) => a.tier === "potential") ?? [];
  const untestedItems = impact?.impact.untested;
  const untested = Array.isArray(untestedItems) ? untestedItems : null;
  const profile = graph?.profile;
  const displayName = (nodeId: string) => fullGraph?.nodes.find((node) => node.id === nodeId)?.name ?? shortId(nodeId);
  const impactGroupItems = (items: ImpactResponse["impact"]["affected"]) =>
    items.map((item) => ({
      ...item,
      label: displayName(item.node_id),
      path: item.path.map(displayName),
    }));
  const edgeCounts = useMemo(() => {
    const counts = { static: 0, inferred: 0, runtime: 0 };
    for (const e of fullGraph?.edges ?? []) {
      if (e.evidence === "static" || e.evidence === "inferred" || e.evidence === "runtime") counts[e.evidence]++;
    }
    return counts;
  }, [fullGraph]);

  return (
    <div className="site" ref={rootRef} data-theme={theme}>
      <header className={`top-nav${menuOpen ? " top-nav--open" : ""}`}>
        <div className="container top-nav__inner">
          <a className="logo" href="#top" aria-label="CodeTrail home">
            <span className="logo__mark" aria-hidden="true">
              <span className="logo__dot" /><span className="logo__dot" /><span className="logo__dot logo__dot--amber" />
            </span>
            <span className="logo__wordmark">CodeTrail</span>
          </a>
          <button
            className="menu-toggle"
            type="button"
            onClick={() => setMenuOpen((open) => !open)}
            aria-expanded={menuOpen}
            aria-controls="primary-nav"
            aria-label={menuOpen ? "Close navigation menu" : "Open navigation menu"}
          >
            <span>Menu</span>
            <span className="menu-toggle__icon" aria-hidden="true">{menuOpen ? "−" : "+"}</span>
          </button>
          <div className="top-nav__status">YOUR CODE STAYS HERE <span aria-hidden="true">·</span> READY TO EXPLORE</div>
          <nav className="primary-nav" id="primary-nav" aria-label="Primary" hidden={!menuOpen}>
            <a className="nav__link" href="#workspace" onClick={() => setMenuOpen(false)}>Explore</a>
            <a className="nav__link" href="#ask" onClick={() => setMenuOpen(false)}>Ask a question</a>
            <button className="theme-toggle" type="button" onClick={() => setTheme((t) => t === "dark" ? "light" : "dark")} aria-label="Toggle color theme">
              <span className="theme-toggle__dot" aria-hidden="true" />
              {theme === "dark" ? "Light" : "Dark"}
            </button>
          </nav>
        </div>
      </header>

      <main id="top">
        <section className="hero">
          <div className="container hero__inner">
            <div className="hero__copy">
              <p className="hero__eyebrow">Understand your code, faster</p>
              <h1 className="hero__title">See how your code connects.</h1>
              <p className="hero__lead">
                Choose a function or file to see what uses it, follow the arrows, and open the code behind each connection.
              </p>

              <form className="repo-form" onSubmit={onAnalyzeSubmit}>
                <label className="field">
                  <span className="field__label">Open a codebase</span>
                  <input className="input" value={pathInput} onChange={(e) => setPathInput(e.target.value)} placeholder="Folder path, ZIP file, or GitHub link" spellCheck={false} />
                </label>
                <button className="btn btn--primary" type="submit" disabled={analyzeState === "loading"}>
                  {analyzeState === "loading" ? "Getting things ready..." : "Explore this code"}
                </button>
              </form>

              {error ? <div className="notice notice--error" role="status" style={{ marginTop: 12 }}>{error}</div> : null}
            </div>

            <div className="hero__panel" aria-label="Analysis summary">
              <div className="hero__panel__label">Looking at</div>
              <div className="hero__panel__target">{graph?.root ?? repoPath}</div>

              <div className="hero__panel__stats">
                <div>
                  <span className="hero__stat__value">{graph?.files_scanned ?? "—"}</span>
                  <span className="hero__stat__label">Files</span>
                </div>
                <div>
                  <span className="hero__stat__value">{graph?.stats?.node_count ?? "—"}</span>
                  <span className="hero__stat__label">Code pieces</span>
                </div>
                <div>
                  <span className="hero__stat__value">{graph?.stats?.edge_count ?? "—"}</span>
                  <span className="hero__stat__label">Connections</span>
                </div>
              </div>

              <ul className="hero__panel__list">
                <li><span className="evidence-dot evidence-dot--static" />Found in code <span className="hero__panel__list__meta">{edgeCounts.static}</span></li>
                <li><span className="evidence-dot evidence-dot--inferred" />Possible links <span className="hero__panel__list__meta">{edgeCounts.inferred}</span></li>
                <li><span className="evidence-dot evidence-dot--runtime" />Seen while running <span className="hero__panel__list__meta">{edgeCounts.runtime}</span></li>
                <li><span>Check by hand</span> <span className="hero__panel__list__meta">{graph?.stats?.unresolved_count ?? 0}</span></li>
              </ul>

              <div style={{ marginTop: 16, paddingTop: 12, borderTop: "1px solid var(--ct-border)", display: "grid", gap: 6, fontSize: 12, color: "var(--ct-text-muted)" }}>
                <div><span style={{ color: "var(--ct-text)" }}>Language</span> · {profileList(profile?.languages)}</div>
                <div><span style={{ color: "var(--ct-text)" }}>Built with</span> · {profileList(profile?.frameworks)}</div>
                <div><span style={{ color: "var(--ct-text)" }}>Starts here</span> · {profileList(profile?.entrypoints)}</div>
                <div><span style={{ color: "var(--ct-text)" }}>Main folders</span> · {moduleCount(profile)}</div>
              </div>
            </div>
          </div>
        </section>

        <div className="container">
          <div className="workspace" id="workspace">
            <div className="panel panel--map">
              <div className="panel__header">
                <div>
                  <h2 className="panel__title">How this code connects</h2>
                  <p className="panel__sub">Follow an arrow from the code that uses something to the code it uses. Select a box to open its source below.</p>
                </div>
                <div className="panel__meta">{graphState === "loading" ? "Loading..." : selectedNode ? selectedNode.name : "Choose a code piece"}</div>
              </div>
              <div className="panel__body">
                {graphError ? <div className="notice notice--error" role="status">{graphError}</div> : null}
                {!graphError && graphState === "loading" && !fullGraph ? <div className="empty">Loading the connections...</div> : !fullGraph ? <div className="empty">Explore a codebase to see its connections.</div> : !selectedId ? <div className="empty">Choose a code piece to see what it connects to.</div> : neighborhood.nodes.length === 0 ? <div className="empty">This code piece isn't in the current map.</div> : (
                  <div className="graph-shell">
                    <div className="graph-canvas">
                      <ReactFlow nodes={neighborhood.nodes} edges={neighborhood.edges} nodeTypes={nodeTypes} onNodeClick={onGraphNodeClick} fitView fitViewOptions={{ padding: 0.22 }} minZoom={0.2} maxZoom={1.4} proOptions={{ hideAttribution: true }} nodesDraggable={false} nodesConnectable={false} elementsSelectable>
                        <Background color="var(--ct-border)" gap={24} size={1} />
                        <Controls showInteractive={false} />
                      </ReactFlow>
                    </div>
                    <div className="graph-legend" aria-label="What the lines mean">
                      <span className="graph-legend__title">Line key</span>
                      <span className="graph-legend__item"><span className="graph-legend__line graph-legend__line--static" />Found in code</span>
                      <span className="graph-legend__item"><span className="graph-legend__line graph-legend__line--inferred" />Possible link</span>
                      <span className="graph-legend__item"><span className="graph-legend__line graph-legend__line--runtime" />Seen while running</span>
                    </div>
                  </div>
                )}
              </div>
            </div>

            <div className="panel panel--symbols">
              <div className="panel__header">
                <div>
                  <h2 className="panel__title">Code pieces</h2>
                  <p className="panel__sub">Search for a function, class, or file to explore.</p>
                </div>
                <div className="panel__meta">{nodesTotal}</div>
              </div>
              <div className="panel__body panel__body--flush">
                <div className="filters" style={{ padding: 12, paddingBottom: 0 }}>
                  <label className="field">
                    <span className="field__label">Search</span>
                    <input className="input" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Find a function, class, or file" spellCheck={false} />
                  </label>
                  <label className="field">
                    <span className="field__label">Kind</span>
                    <select className="select" value={typeFilter} onChange={(e) => setTypeFilter(e.target.value)}>
                      <option value="">All</option>
                      <option value="function">Function</option>
                      <option value="class">Class</option>
                      <option value="file">File</option>
                      <option value="test">Test</option>
                      <option value="endpoint">Route</option>
                    </select>
                  </label>
                </div>
                <div className="symbol-list-wrap">
                  {nodesState === "loading" ? <div className="empty">Loading code pieces...</div> : nodes.length === 0 ? <div className="empty">No code pieces match. Try a shorter search.</div> : (
                    <ul className="symbol-list">
                      {nodes.map((node) => (
                        <li key={node.id}>
                          <button type="button" className={`symbol-item${selectedId === node.id ? " symbol-item--active" : ""}`} onClick={() => inspectInSource(node.id)}>
                            <span className="symbol-item__top">
                              <span className="symbol-item__name">{node.name}</span>
                              <span className="symbol-item__type">
                                {nodeTypeLabel(node.type)}
                                {typeof node.metadata?.role === "string" && node.metadata.role !== "source" && codeRoleLabel(node.metadata.role)
                                  ? ` · ${codeRoleLabel(node.metadata.role)}`
                                  : ""}
                              </span>
                            </span>
                            <span className="symbol-item__meta mono">{node.file}:{node.line_start}</span>
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </div>
            </div>
          </div>

          <div className="workspace" style={{ paddingTop: 0 }}>
            <div className="panel">
              <div className="panel__header">
                <div>
                  <h2 className="panel__title">What could change?</h2>
                  <p className="panel__sub">See what uses this code, and what might be connected further along.</p>
                </div>
                <div className="panel__meta">{detailState === "loading" ? "Loading..." : impact ? `${impact.impact.affected.length} code pieces` : ""}</div>
              </div>
              <div className="panel__body">
                {detailError ? <div className="notice notice--error" role="status">{detailError}</div> : null}
                {!selectedNode ? <div className="empty">Choose a code piece to see what might change.</div> : (
                  <div className="stack">
                    <div className="target-card">
                      <div className="target-card__name">{selectedNode.name}</div>
                      <div className="target-card__meta mono">{selectedNode.file}:{selectedNode.line_start}-{selectedNode.line_end}</div>
                      <div className="target-card__summary">
                        <span className="pill pill--direct">Uses this: {direct.length}</span>
                        <span className="pill pill--transitive">Through other code: {transitive.length}</span>
                        <span className="pill pill--potential">May be affected: {potential.length}</span>
                      </div>
                    </div>

                    <div className="impact-groups">
                      <ImpactGroup title="Uses this code" tone="direct" items={impactGroupItems(direct)} onSelect={inspectInSource} />
                      <ImpactGroup title="Uses it through other code" tone="transitive" items={impactGroupItems(transitive)} onSelect={inspectInSource} />
                      <ImpactGroup title="May be affected" tone="potential" items={impactGroupItems(potential)} onSelect={inspectInSource} />
                    </div>

                    <div className="two-col">
                      <div className="subpanel">
                        <div className="subpanel__title">Tests to check</div>
                        {tests?.tests.length ? (
                          <ul className="plain-list">
                            {tests.tests.slice(0, 8).map((t) => (
                              <li key={`${t.node_id}-${t.link_type}-${t.evidence}`}>
                                <button type="button" className="plain-list__button" onClick={() => inspectInSource(t.node_id)}>
                                  <span className="plain-list__main">{displayName(t.node_id)}</span>
                                  <span className="plain-list__meta">{evidenceLabel(t.evidence)} · {relationshipLabel(t.link_type)} · Show code</span>
                                </button>
                              </li>
                            ))}
                          </ul>
                        ) : <div className="empty empty--small">We couldn't find a test linked to this code.</div>}
                      </div>
                      <div className="subpanel">
                        <div className="subpanel__title">Code with no linked test</div>
                        {untested?.length ? (
                          <ul className="plain-list">
                            {untested.slice(0, 8).map((nodeId) => {
                              const node = fullGraph?.nodes.find((candidate) => candidate.id === nodeId);
                              return (
                                <li key={nodeId}>
                                  <button type="button" className="plain-list__button" onClick={() => inspectInSource(nodeId)}>
                                    <span className="plain-list__main">{node?.name ?? shortId(nodeId)}</span>
                                    <span className="plain-list__meta">{node?.file ?? nodeId} · Show code</span>
                                  </button>
                                </li>
                              );
                            })}
                          </ul>
                        ) : untested === null ? (
                          <div className="empty empty--small">
                            {detailState === "loading"
                              ? "Checking for linked tests..."
                              : "Test links aren't available yet. Restart CodeTrail's local service, then try again."}
                          </div>
                        ) : <div className="empty empty--small">We found a test link for each affected code piece.</div>}
                      </div>
                      <div className="subpanel">
                        <div className="subpanel__title">Worth a closer look</div>
                        {impact?.impact.review.length ? (
                          <ul className="plain-list">
                            {impact.impact.review.slice(0, 6).map((r, i) => (
                              <li key={`${r.node}-${r.file}-${r.line}-${i}`}>
                                <button type="button" className="plain-list__button" onClick={() => inspectInSource(r.node)}>
                                  <span className="plain-list__main">{reviewMessage(r.reason)}</span>
                                  <span className="plain-list__meta">{r.file}:{r.line} · Show code</span>
                                </button>
                              </li>
                            ))}
                          </ul>
                        ) : <div className="empty empty--small">Nothing to double-check for this code piece.</div>}
                      </div>
                    </div>
                  </div>
                )}
              </div>
            </div>

            <div className="panel panel--ask" id="ask">
              <div className="panel__header">
                <div>
                  <h2 className="panel__title">Ask about this code</h2>
                  <p className="panel__sub">Get a plain-language answer based on this code and the connections shown above.</p>
                </div>
                <div className="panel__meta">On this computer</div>
              </div>
              <div className="panel__body">
                <form className="ask-form" onSubmit={onExplain}>
                  <label className="field">
                    <span className="field__label">Question</span>
                    <textarea className="textarea" value={question} onChange={(e) => setQuestion(e.target.value)} rows={4} placeholder="What uses this? Where should I look next?" />
                  </label>
                  <div className="button-row">
                    <button className="btn btn--primary" type="submit" disabled={!selectedNode || explainState === "loading"}>{explainState === "loading" ? "Writing an answer..." : "Explain this code"}</button>
                    <button className="btn btn--secondary" type="button" onClick={() => void onEvidenceOnly()} disabled={!selectedNode || explainState === "loading"}>Show connection details</button>
                  </div>
                  {explainError ? <div className="notice notice--error" role="status">{explainError}</div> : null}
                </form>
                <div className="ask-output" style={{ marginTop: 16 }}>
                  {answer ? <div className="answer">{answer}</div> : null}
                  {evidence ? (
                    <div className="evidence">
                      <p className="evidence__intro">These are the code links and relationships CodeTrail found for {selectedNode?.name ?? "this code"}.</p>
                      <details>
                        <summary>Show technical details</summary>
                        <pre className="evidence__raw">{evidence}</pre>
                      </details>
                    </div>
                  ) : <div className="empty">Ask a question or show the connections CodeTrail found.</div>}
                </div>
              </div>
            </div>
          </div>

          <div className="panel" id="source" style={{ marginBottom: 64 }}>
            <div className="panel__header">
              <div>
                <h2 className="panel__title">Code for this piece</h2>
                <p className="panel__sub">These are the exact lines from the file. Choose any box or code piece to see its source here.</p>
              </div>
              <div className="panel__meta mono">{selectedNode ? `${selectedNode.file}:${selectedNode.line_start}` : ""}</div>
            </div>
            {source ? (
              <pre className="source-block">
                {source.lines.map((line) => {
                  const inFocus = selectedNode && line.line >= selectedNode.line_start && line.line <= selectedNode.line_end;
                  return (
                    <div key={line.line} className={`source-line${inFocus ? " source-line--focus" : ""}`}>
                      <span className="source-line__no">{line.line}</span>
                      <span className="source-line__text">{line.text || " "}</span>
                    </div>
                  );
                })}
              </pre>
            ) : <div className="panel__body"><div className="empty">Choose a box above to open its code here.</div></div>}
          </div>
        </div>
      </main>
    </div>
  );
}

function ImpactGroup(props: { title: string; tone: "direct" | "transitive" | "potential"; items: Array<{ node_id: string; label: string; path: string[]; evidence_path: string[] }>; onSelect: (nodeId: string) => void }) {
  return (
    <div className={`impact-group impact-group--${props.tone}`}>
      <div className="impact-group__head">
        <span className="impact-group__title">{props.title}</span>
        <span className="impact-group__count">{props.items.length}</span>
      </div>
      {props.items.length === 0 ? <div className="empty empty--small">Nothing found</div> : (
        <ul className="impact-list">
          {props.items.slice(0, 6).map((item) => (
            <li className="impact-item" key={`${props.title}-${item.node_id}-${item.path.join(">")}`}>
              <button type="button" className="impact-item__button" onClick={() => props.onSelect(item.node_id)} aria-label={`Show code for ${item.label}`}>
                <span className="impact-item__name">{item.label}</span>
                <span className="impact-item__meta">{evidencePathLabel(item.evidence_path)} · Path: {item.path.map(shortId).join(", then ")}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

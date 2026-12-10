import { useEffect, useState } from "react";
import { api } from "../api";

export interface TraceNode {
  step_id: number;
  agent: string;
  kind: "tool_call" | "llm_call" | "decision";
  tool?: string | null;
  input: string;
  output: string;
  tokens_in: number;
  tokens_out: number;
  cost_usd: number;
  cost_estimated_usd?: number;
  latency_ms: number;
  retries: number;
  model?: string | null;
  cache_hit: boolean;
  error?: string | null;
  children: TraceNode[];
}
export interface TraceSummary {
  n_steps: number;
  cost_usd: number;
  cost_estimated_usd?: number;
  tokens_in?: number;
  tokens_out?: number;
  latency_ms: number;
  cache_hits: number;
  errors: number;
}
export interface TraceData { summary: TraceSummary; tree: TraceNode[] }

const KIND: Record<TraceNode["kind"], string> = { tool_call: "tool", llm_call: "LLM", decision: "decision" };
const short = (t: string, n = 160) => (t.length > n ? `${t.slice(0, n)}…` : t);

function Step({ n }: { n: TraceNode }) {
  const cost = n.cost_usd || n.cost_estimated_usd || 0;
  return (
    <li data-testid={`step-${n.step_id}`} className="border-l pl-2 my-1">
      <details>
        <summary className="cursor-pointer">
          <span className="text-xs bg-slate-100 px-1 rounded mr-1">{KIND[n.kind]}</span>
          <b>{n.agent}</b>{n.tool ? ` · ${n.tool}` : ""}
          <span className="text-xs text-slate-600">
            {" "}· {n.latency_ms} ms
            {n.tokens_in + n.tokens_out > 0 && ` · ${n.tokens_in}+${n.tokens_out} tokens`}
            {cost > 0 && ` · $${cost.toFixed(4)}${n.cost_usd ? "" : " (estimate)"}`}
            {n.retries > 0 && ` · ${n.retries} retries`}
            {n.cache_hit && " · cache hit"}
          </span>
          {n.error && <span className="text-xs text-red-600"> · {short(n.error, 80)}</span>}
          {n.kind === "decision" && <span className="text-xs"> → {short(n.output, 120)}</span>}
        </summary>
        <div className="text-xs space-y-1 my-1">
          {n.model && <p>model: {n.model}</p>}
          <p><b>input</b> <code className="whitespace-pre-wrap break-all">{short(n.input, 1500)}</code></p>
          <p><b>output</b> <code className="whitespace-pre-wrap break-all">{short(n.output, 1500)}</code></p>
        </div>
      </details>
      {n.children.length > 0 && <ul className="ml-3">{n.children.map((c) => <Step key={c.step_id} n={c} />)}</ul>}
    </li>
  );
}

/** The run's trace as a tree: every agent step, tool call and decision, with tokens, cost and latency. */
export function TraceView({ runId, onClose }: { runId: string; onClose: () => void }) {
  const [data, setData] = useState<TraceData | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api<TraceData>(`/runs/${runId}/trace`).then(setData, (e: Error) => setError(`Trace not available: ${e.message}`));
  }, [runId]);
  const s = data?.summary;
  return (
    <section aria-label="run trace" className="bg-white p-4 rounded shadow text-sm space-y-2">
      <header className="flex items-center gap-2">
        <h3 className="font-semibold">Trace of {runId}</h3>
        <button className="ml-auto text-xs underline" onClick={onClose}>Close</button>
      </header>
      {error && <p role="alert" className="text-red-600">{error}</p>}
      {!data && !error && <p>Loading…</p>}
      {s && (
        <p data-testid="trace-summary" className="text-xs">
          {s.n_steps} steps · {(s.tokens_in ?? 0) + (s.tokens_out ?? 0)} tokens · ${s.cost_usd.toFixed(4)} measured
          {(s.cost_estimated_usd ?? 0) > 0 && ` + $${(s.cost_estimated_usd ?? 0).toFixed(4)} estimated`} · {s.latency_ms} ms ·{" "}
          {s.cache_hits} cache hits · {s.errors} errors
        </p>
      )}
      {data && <ul>{data.tree.map((n) => <Step key={n.step_id} n={n} />)}</ul>}
    </section>
  );
}

import { useCallback, useEffect, useState } from "react";
import { api, ApiError, post, put, setOnExpired, setToken, type DimensionScore, type Profile, type RunEvent, type Verdict } from "./api";
import { ApprovalModal, type Approval } from "./components/ApprovalModal";
import { AuthForm } from "./components/AuthForm";
import { CompareTable, type CompareData } from "./components/CompareTable";
import { DiscoverResults, type Ranked } from "./components/DiscoverResults";
import { History, type IdeaRow } from "./components/History";
import { LiveRunPanel } from "./components/LiveRunPanel";
import { ProfileForm } from "./components/ProfileForm";
import { TraceView } from "./components/TraceView";
import { VerdictCard, type ChallengeResult, type EvidenceUrls } from "./components/VerdictCard";

interface Question { id: string; question: string; why: string }

export default function App() {
  const [authed, setAuthed] = useState(false);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [mode, setMode] = useState<"validate" | "discover">("validate");
  const [text, setText] = useState("");
  const [runId, setRunId] = useState<string | null>(null);
  const [questions, setQuestions] = useState<Question[]>([]);
  const [approval, setApproval] = useState<Approval | null>(null);
  const [verdict, setVerdict] = useState<Verdict | null>(null);
  const [ranked, setRanked] = useState<Ranked[] | null>(null); // null = no Discover result yet
  const [notice, setNotice] = useState<string | null>(null);
  const [traceRun, setTraceRun] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const [approvalError, setApprovalError] = useState<string | null>(null);
  const [ideas, setIdeas] = useState<IdeaRow[]>([]);
  const [compare, setCompare] = useState<CompareData | null>(null);
  const [error, setError] = useState<string | null>(null);

  const reset = useCallback(() => {
    setError(null); setVerdict(null); setRanked(null); setNotice(null); setQuestions([]); setApproval(null); setApprovalError(null); setCompare(null);
  }, []);
  const logout = useCallback((message: string | null = null) => {
    setToken(null); setAuthed(false); setProfile(null); setRunId(null); setRunning(false); setIdeas([]); setText(""); reset(); setError(message);
  }, [reset]);
  useEffect(() => setOnExpired(() => logout("Your session has expired. Please log in again.")), [logout]);
  /** Every action that talks to the gateway: a failure is shown, never swallowed. */
  const attempt = async (f: () => Promise<void>) => {
    setError(null);
    try { await f(); } catch (err) { setError((err as Error).message); }
  };

  const login = async (m: "login" | "register", email: string, password: string) => {
    const r = await post<{ token: string }>(`/auth/${m}`, { email, password });
    setToken(r.token);
    setError(null);
    setAuthed(true);
    api<Profile>("/profile").then(setProfile).catch(() => setProfile(null));
  };

  const [evidenceUrls, setEvidenceUrls] = useState<EvidenceUrls>({});
  useEffect(() => {
    const ids = [...new Set(verdict?.scores.flatMap((s) => s.evidence_ids) ?? [])];
    if (ids.length) post<EvidenceUrls>("/evidence/links", { ids }).then(setEvidenceUrls).catch(() => setEvidenceUrls({}));
  }, [verdict]);

  const refreshHistory = useCallback(() => api<IdeaRow[]>("/ideas").then(setIdeas).catch(() => undefined), []);
  useEffect(() => { if (authed) refreshHistory(); }, [authed, refreshHistory]);

  const onEvent = useCallback((e: RunEvent) => {
    if (e.payload.child) return; // child validate runs inside Discover
    if (e.type === "question") setQuestions((q) => [...q, e.payload as unknown as Question]);
    if (e.type === "approval_required") { setApprovalError(null); setApproval(e.payload as unknown as Approval); }
    if (e.type === "error" || e.type === "result") { setRunning(false); setQuestions([]); setApproval(null); }
    if (e.type === "error") setError(String(e.payload.reason ?? e.payload.error));
    if (e.type === "result") {
      if (e.payload.verdict) setVerdict(e.payload.verdict as Verdict);
      if (e.payload.ranked) { setRanked(e.payload.ranked as Ranked[]); setNotice((e.payload.notice as string | null) ?? null); }
      refreshHistory();
    }
  }, [refreshHistory]);

  const start = async () => {
    reset();
    setRunning(true);
    try {
      const r = mode === "validate" ? await post<{ run_id: string }>("/validate", { idea_text: text })
        : await post<{ run_id: string }>("/discover", { niche: text || null, count: 8 });
      setRunId(r.run_id);
    } catch (err) { setRunning(false); setError((err as Error).message); }
  };

  const answer = (q: Question, a: string) => attempt(async () => {
    await post(`/runs/${runId}/answer`, { question_id: q.id, answer: a });
    setQuestions((qs) => qs.filter((x) => x.id !== q.id));
  });
  const skip = (q: Question) => attempt(async () => {
    await post(`/runs/${runId}/answer`, { question_id: q.id, answer: "", skip: true });
    setQuestions([]); // one skip continues the run with typical values for every open question
  });
  const decide = async (ok: boolean) => {
    setApprovalError(null);
    try {
      await post(`/runs/${runId}/approve`, { approve: ok });
      setApproval(null);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) setApproval(null); // already decided
      else setApprovalError(`Not sent: ${(err as Error).message}. Please try again.`);
    }
  };
  const openVersion = (id: string, v: number) => attempt(async () => {
    const vs = await api<{ version: number; verdict: Verdict | null }[]>(`/ideas/${id}/versions`);
    const found = vs.find((x) => x.version === v)?.verdict ?? null;
    if (!found) throw new Error("This version has no verdict yet.");
    setVerdict(found);
  });

  const applyWhatIf = (i: number) => attempt(async () => {
    if (!verdict) return;
    const r = await post<{ run_id: string }>(`/ideas/${verdict.idea_id}/whatif`, { from_version: verdict.version, option_index: i });
    setVerdict(null);
    setRunning(true);
    setRunId(r.run_id);
  });

  const challenge = (s: DimensionScore) => post<ChallengeResult>(`/ideas/${verdict!.idea_id}/challenge`, {
    version: verdict!.version, dimension: s.dimension, claim_text: s.reason, evidence_ids: s.evidence_ids,
  }).then((r) => { if (r.verdict) setVerdict(r.verdict); return r; });

  if (!authed) return <>{error && <p role="alert" className="text-center mt-4 text-red-600 text-sm">{error}</p>}<AuthForm onSubmit={login} /></>;
  return (
    <main className="max-w-5xl mx-auto p-4 grid gap-4 md:grid-cols-3">
      <div className="space-y-4">
        <button className="text-sm underline" onClick={() => logout()}>Log out</button>
        <ProfileForm key={profile?.profile_version ?? 0} initial={profile} onSave={async (p) => { const s = await put<Profile>("/profile", p); setProfile(s); return s; }} />
        <History ideas={ideas} onOpen={openVersion}
          onCompare={(a, b) => attempt(async () => setCompare(await api<CompareData>(`/compare?a=${a}&b=${b}`)))} />
      </div>
      <div className="md:col-span-2 space-y-4">
        <section className="bg-white p-4 rounded shadow space-y-2">
          <div className="flex gap-2">{(["validate", "discover"] as const).map((m) => (
            <button key={m} onClick={() => setMode(m)} className={`px-3 py-1 rounded ${mode === m ? "bg-indigo-600 text-white" : "border"}`}>{m === "validate" ? "Validate" : "Discover"}</button>))}
          </div>
          <textarea aria-label="idea" maxLength={2000} className="border w-full p-2" rows={3} value={text} onChange={(e) => setText(e.target.value)}
            placeholder={mode === "validate" ? "Describe your idea" : "Optional niche, e.g. campus events"} />
          <button onClick={start} disabled={running || (mode === "validate" && !text.trim())} className="bg-indigo-600 text-white px-4 py-1 rounded disabled:opacity-40">{running ? "Running…" : "Start"}</button>
          {error && <p role="alert" className="text-red-600 text-sm">{error}</p>}
        </section>
        {runId && <LiveRunPanel key={runId} runId={runId} onEvent={onEvent} />}
        {runId && <button className="text-xs underline" onClick={() => setTraceRun(runId)}>View trace of this run</button>}
        {questions.map((q) => <QuestionBox key={q.id} q={q} onAnswer={answer} onSkip={skip} />)}
        {approval && runId && <ApprovalModal approval={approval} error={approvalError} onDecide={decide} />}
        {ranked && (ranked.length === 0 || notice) && <p role="status" className="bg-white p-4 rounded shadow text-sm">{notice ?? "No ideas were found. Try another niche."}</p>}
        {ranked && ranked.length > 0 && <DiscoverResults rows={ranked} onOpen={(r) => openVersion(r.idea_id, r.version)} />}
        {verdict && <VerdictCard key={`${verdict.idea_id}@${verdict.version}`} v={verdict} evidenceUrls={evidenceUrls} onApply={applyWhatIf} onChallenge={challenge} onTrace={setTraceRun} />}
        {traceRun && <TraceView key={traceRun} runId={traceRun} onClose={() => setTraceRun(null)} />}
        {compare && <CompareTable data={compare} />}
        <p className="text-xs text-slate-500">Decision support, not a prediction of success.</p>
      </div>
    </main>
  );
}

function QuestionBox({ q, onAnswer, onSkip }: { q: Question; onAnswer: (q: Question, a: string) => void; onSkip: (q: Question) => void }) {
  const [a, setA] = useState("");
  return (
    <div className="bg-amber-50 p-3 rounded text-sm space-y-1">
      <p>{q.question} <span className="text-xs text-slate-500">({q.why})</span></p>
      <input aria-label={`answer ${q.id}`} className="border p-1 w-full" value={a} onChange={(e) => setA(e.target.value)} />
      <button className="text-xs border px-2 rounded disabled:opacity-40" disabled={!a.trim()} onClick={() => onAnswer(q, a)}>Answer</button>
      <button className="text-xs underline ml-2" onClick={() => onSkip(q)}>Skip questions</button>
    </div>
  );
}

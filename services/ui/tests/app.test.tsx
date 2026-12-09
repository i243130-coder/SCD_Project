import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import App from "../src/App";
import { subscribe, type RunEvent } from "../src/api";
import { verdict } from "./fixtures";

/** A fake gateway: the first matching route answers; a number is an error status. */
let routes: [RegExp, unknown][] = [];
let calls: { url: string; body: unknown }[] = [];
let streams: { url: string; onmessage?: (m: { data: string }) => void; onerror?: () => void; close: () => void }[] = [];

beforeEach(() => {
  calls = [];
  streams = [];
  routes = [
    [/auth/, { token: "jwt-secret" }],
    [/ticket$/, { ticket: "t1" }],
    [/answer$/, { accepted: true, resumed: true }],
    [/(validate|discover)$/, { run_id: "run_1" }],
    [/versions$/, [{ version: 1, verdict: verdict() }]],
    [/ideas$/, [{ id: "idea_1", title: "RSVP", versions: 1, latest_verdict: null }, { id: "idea_2", title: "Other", versions: 1, latest_verdict: null }]],
  ];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const hit = routes.find(([rx]) => rx.test(url))?.[1] ?? 404;
    const ok = typeof hit !== "number";
    return { ok, status: ok ? 200 : hit, statusText: "", headers: new Headers(), json: async () => (ok ? hit : { detail: `status ${hit}` }) };
  }));
  vi.stubGlobal("EventSource", class {
    close = vi.fn();
    constructor(public url: string) { streams.push(this as never); }
  });
});
afterEach(() => vi.unstubAllGlobals());

const set = (rx: RegExp, answer: unknown) => routes.unshift([rx, answer]);
const emit = (type: RunEvent["type"], payload: object) =>
  act(() => streams[streams.length - 1].onmessage?.({ data: JSON.stringify({ type, run_id: "run_1", ts: "", payload }) }));

async function login() {
  render(<App />);
  await userEvent.type(screen.getByLabelText("email"), "a@example.com");
  await userEvent.type(screen.getByLabelText("password"), "password1");
  await userEvent.click(screen.getAllByRole("button")[0]);
  await screen.findByText("RSVP v1");
}
async function startRun(mode = "Validate") {
  await login();
  await userEvent.click(screen.getByText(mode));
  await userEvent.type(screen.getByLabelText("idea"), "RSVP tool");
  await userEvent.click(screen.getByText("Start"));
  await waitFor(() => expect(streams).toHaveLength(1));
}

it("the verdict card opened from history links to the real source pages", async () => {
  set(/evidence\/links$/, { "card_risk#c0": { url: "https://news.ycombinator.com/item?id=1", source: "hackernews" } });
  await login();
  await userEvent.click(screen.getByText("RSVP v1"));
  const link = await screen.findByText("[HN] card_risk#c0");
  expect(link.closest("a")).toHaveAttribute("href", "https://news.ycombinator.com/item?id=1");
});

it("a reconnect does not replay handled events, and the stream closes when the run ends", async () => {
  vi.useFakeTimers();
  const seen: string[] = [];
  subscribe("run_1", (e) => seen.push(e.type));
  await vi.advanceTimersByTimeAsync(0);
  const send = (n: number, type: string, payload = {}) => streams[n].onmessage?.({ data: JSON.stringify({ type, payload }) });
  send(0, "question");
  streams[0].onerror?.();
  await vi.advanceTimersByTimeAsync(2000);
  send(1, "question"); // replayed history
  send(1, "result", { child: "idea 1" });
  send(1, "result");
  streams[1].onerror?.();
  await vi.advanceTimersByTimeAsync(5000);
  vi.useRealTimers();
  expect(seen).toEqual(["question", "result", "result"]);
  expect(streams).toHaveLength(2);
});

it("Start is disabled during a run, and the login token is never in a URL", async () => {
  await startRun();
  expect(screen.getByText("Running…")).toBeDisabled();
  expect(streams[0].url).toContain("ticket=t1");
  expect([...calls.map((c) => c.url), streams[0].url].join()).not.toContain("jwt-secret");
  emit("result", { verdict: verdict() });
  expect(screen.getByText("Start")).toBeEnabled();
});

it("Skip continues without answers", async () => {
  await startRun();
  emit("question", { id: "q_scope", question: "How big?", why: "hours" });
  await userEvent.click(screen.getByText("Skip questions"));
  await waitFor(() => expect(screen.queryByText(/How big/)).toBeNull());
  expect(calls.find((c) => c.url.endsWith("/answer"))?.body).toMatchObject({ question_id: "q_scope", skip: true });
});

it("a failed approval shows why and can be repeated", async () => {
  await startRun();
  emit("approval_required", { action: "deep_search", estimated_cost_usd: 0.03, current_spend: 0, budget_usd: 0.025 });
  set(/approve$/, 502);
  await userEvent.click(screen.getByText("Approve"));
  expect(await screen.findByText(/Not sent: status 502/)).toBeInTheDocument();
  set(/approve$/, { accepted: true });
  await userEvent.click(screen.getByText("Approve"));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

it("an empty Discover result says why", async () => {
  await startRun("Discover");
  emit("result", { ranked: [], notice: "No open requests about \"beekeeping\"" });
  expect(screen.getByRole("status")).toHaveTextContent("beekeeping");
});

it("ideas from other niches come with the reason", async () => {
  await startRun("Discover");
  const row = { rank: 1, title: "RSVP helper", verdict: "GO", stability: "STABLE", score: 70, reason: "r", idea_id: "i", version: 1 };
  emit("result", { ranked: [row], notice: "No open requests about \"beekeeping\" were found, so these ideas answer requests from other niches." });
  expect(screen.getByRole("status")).toHaveTextContent("other niches");
  expect(screen.getByText("RSVP helper")).toBeInTheDocument();
});

it("the verdict card opens the run's trace with steps, tool calls, tokens and cost", async () => {
  const step = (id: number, more: object) => ({ step_id: id, agent: "a", kind: "tool_call", input: "in", output: "out", tokens_in: 0, tokens_out: 0, cost_usd: 0, latency_ms: 5, retries: 0, cache_hit: false, children: [], ...more });
  set(/runs\/run_1\/trace$/, {
    summary: { n_steps: 3, cost_usd: 0.0012, cost_estimated_usd: 0.002, tokens_in: 900, tokens_out: 100, latency_ms: 40, cache_hits: 0, errors: 0 },
    tree: [step(1, { agent: "kb_search", children: [step(2, { agent: "sanitiser", kind: "decision", output: "neutralised 1 instruction-like passage" })] }),
      step(3, { agent: "risk_scorer", kind: "llm_call", tokens_in: 900, tokens_out: 100, cost_usd: 0.0012 })],
  });
  await login();
  await userEvent.click(screen.getByText("RSVP v1"));
  await userEvent.click(await screen.findByText("View trace"));
  expect(await screen.findByTestId("trace-summary")).toHaveTextContent("3 steps · 1000 tokens · $0.0012 measured + $0.0020 estimated");
  expect(screen.getByTestId("step-2")).toHaveTextContent("sanitiser");
  expect(screen.getByTestId("step-3")).toHaveTextContent("900+100 tokens · $0.0012");
  expect(calls.some((c) => c.url.endsWith("/runs/run_1/trace"))).toBe(true);
});

it("a failed profile save and a failed what-if are shown", async () => {
  set(/whatif$/, 503);
  set(/profile$/, 500);
  await login();
  await userEvent.type(screen.getByLabelText("skills"), "python");
  await userEvent.click(screen.getByText("Save"));
  expect(await screen.findByText(/Profile not saved: status 500/)).toBeInTheDocument();
  await userEvent.click(screen.getByText("RSVP v1"));
  await userEvent.click(await screen.findByText("Apply"));
  expect(await screen.findByText("status 503")).toBeInTheDocument();
});

it("a challenge result does not stay on the next idea's card", async () => {
  set(/challenge$/, { result: "defended", check: { reason: "quote found" } });
  set(/idea_2\/versions$/, [{ version: 1, verdict: verdict({ idea_id: "idea_2" }) }]);
  await login();
  await userEvent.click(screen.getByText("RSVP v1"));
  await userEvent.click((await screen.findAllByText("Challenge"))[0]);
  expect(await screen.findByText(/Defended/)).toBeInTheDocument();
  await userEvent.click(screen.getByText("Other v1"));
  await waitFor(() => expect(screen.queryByText(/Defended/)).toBeNull());
});

it("compare shows titles; logging out and an expired session return to the login form", async () => {
  set(/compare/, { a: { ref: "idea_1@1", title: "RSVP v1!", verdict: "GO", score: 1 }, b: { ref: "idea_2@1", title: "Other v1!", verdict: "GO", score: 1 }, dimensions: [] });
  await login();
  await userEvent.click(screen.getByLabelText("select idea_1@1"));
  await userEvent.click(screen.getByLabelText("select idea_2@1"));
  await userEvent.click(screen.getByText("Compare"));
  expect(await screen.findByText(/RSVP v1! \(GO\)/)).toBeInTheDocument();
  await userEvent.click(screen.getByText("Log out"));
  expect(screen.getByLabelText("password")).toBeInTheDocument();

  await userEvent.type(screen.getByLabelText("email"), "a@example.com");
  await userEvent.type(screen.getByLabelText("password"), "password1");
  await userEvent.click(screen.getAllByRole("button")[0]);
  await screen.findByText("RSVP v1");
  set(/versions$/, 401);
  await userEvent.click(screen.getByText("RSVP v1"));
  expect(await screen.findByText(/session has expired/)).toBeInTheDocument();
  expect(screen.getByLabelText("password")).toBeInTheDocument();
});

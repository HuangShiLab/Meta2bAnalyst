import { useState, useRef, useEffect, useCallback, useMemo } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Progress } from "@/components/ui/progress";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Switch } from "@/components/ui/switch";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useSessionStore } from "@/stores/sessionStore";
import { useAuthStore } from "@/stores/authStore";
import { authHeaders } from "@/utils/api";
import { PlotlyChart } from "@/components/shared/PlotlyChart";
import { AgentChat } from "@/components/shared/AgentChat";
import {
  Bot,
  User,
  Send,
  Loader2,
  CheckCircle2,
  XCircle,
  AlertCircle,
  Sparkles,
  Dna,
  MessageSquare,
  Zap,
  ChevronRight,
  Upload,
  FileText,
  BarChart3,
  Download,
  Table,
  Pencil,
  Database,
  BookOpen,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { DEMO_DATASETS, loadDemoDataset } from "@/lib/demoDatasets";
import type { PlotlyFigure } from "@/types";

// ───────────────────────────────────────────────────────────────
// TYPES
// ───────────────────────────────────────────────────────────────

interface ChatMessage {
  id: string;
  role: "user" | "agent" | "system";
  content: string;
  timestamp: Date;
  plan?: ExecutionPlan;
  events?: ExecutionEvent[];
  plotData?: PlotlyFigure;
  /** One card per step that produced a figure, in execution order. */
  plots?: { module: string; figure: PlotlyFigure }[];
  /** One stats card per step that produced summary statistics. */
  stepStats?: { module: string; stats: Record<string, unknown> }[];
  stats?: Record<string, unknown>;
  /** Plan is shown but not executed until the user confirms. */
  pendingConfirmation?: boolean;
  /** Analyses found in an uploaded paper that have no platform module. */
  unmatchedAnalyses?: string[];
  /** Clickable candidate intents when the planner needs clarification. */
  suggestions?: { label: string; query: string }[];
  /** What the executor will change in the plan and which steps it will refuse, read before confirmation. */
  preview?: CorrectionPreview;
  /** Measured-average cost of the optional LLM stages after confirmation. */
  llmCostEstimate?: {
    execute: number;
    report_polish_per_call?: number | null;
    interpretation_per_call?: number | null;
    note?: string;
    measured_from_n_calls?: number;
  };
}

interface PlanExplanationStep {
  order: number;
  id: string;
  module: string;
  what: string;
  parameters: string;
  inputs: string;
}

interface PlanExplanation {
  overview: string;
  n_steps: number;
  clarification_needed: boolean;
  steps: PlanExplanationStep[];
}

interface ExecutionPlan {
  n_steps: number;
  steps: { id: string; module: string; description: string; params?: Record<string, any> }[];
  estimated_time: string;
  notes: string[];
  clarification_needed?: boolean;
  explanation?: PlanExplanation | null;
  suggestions?: { label: string; query: string }[];
}

interface ExecutionEvent {
  event_type: string;
  step_id?: string;
  timestamp: number;
  payload: Record<string, any>;
}

// ── Analysis playbooks (study-type plan templates) ─────────────

interface Playbook {
  id: string;
  title: string;
  title_en: string;
  study_type: string;
  article_archetype: string;
  description: string;
  required_data: string[];
  required_columns: Record<string, string>;
  optional_columns: Record<string, string>;
  expected_outputs: string[];
  n_steps: number;
}

interface MetadataColumnInfo {
  name: string;
  is_categorical: boolean;
  n_levels?: number;
  values?: string[];
}

/** Roles whose value is a metadata *level* of the group column, not a column. */
const LEVEL_ROLES = new Set(["reference_level", "reference_group", "comparison_group"]);

// ───────────────────────────────────────────────────────────────
// TEMPLATES
// ───────────────────────────────────────────────────────────────

const QUICK_TEMPLATES = [
  {
    id: "full_pipeline",
    label: "Full pipeline demo",
    icon: <Sparkles className="h-4 w-4" />,
    query: "Run the full pipeline on the demo data: validate the data first, then microbiome PCoA and metabolome PCA, then PERMANOVA for the Visit effect, then differential markers between Day 0 and each later visit, and finally Procrustes and Mantel integrative analyses with a report.",
    highlight: true,
  },
  {
    id: "community_visit",
    label: "Community shifts across visits",
    icon: <BarChart3 className="h-4 w-4" />,
    query: "Does the oral microbiome community structure differ significantly across visits? Show a PCoA and test with PERMANOVA and ANOSIM.",
  },
  {
    id: "markers_only",
    label: "Differential marker screen",
    icon: <Zap className="h-4 w-4" />,
    query: "Compare Day 0 (T4) against each later visit and screen for differential markers in the microbiome (CLR + Wilcoxon) and the metabolome (log1p + Welch) respectively.",
  },
  {
    id: "integration",
    label: "Microbe–metabolite links",
    icon: <Dna className="h-4 w-4" />,
    query: "Analyze associations between microbes and metabolites: start with cross-correlation, then sparse CCA, and finally test overall concordance between the two omics layers with Procrustes and Mantel.",
  },
  {
    id: "metadata_effects",
    label: "Clinical variable effects",
    icon: <FileText className="h-4 w-4" />,
    query: "Do clinical measures such as Plaque and Bleeding significantly affect community structure and metabolic profiles? Test each with PERMANOVA and visualize with RDA.",
  },
];

// ───────────────────────────────────────────────────────────────
// MODULE BADGE COLORS
// ───────────────────────────────────────────────────────────────

const MODULE_COLORS: Record<string, string> = {
  data_validator: "bg-gray-500",
  microbiome_pcoa: "bg-blue-500",
  metabolome_pca: "bg-emerald-500",
  permanova: "bg-purple-500",
  microbiome_marker: "bg-amber-500",
  metabolome_marker: "bg-orange-500",
  procrustes: "bg-rose-500",
  mantel_test: "bg-pink-500",
  sparse_cca: "bg-indigo-500",
  rda: "bg-cyan-500",
  o2pls: "bg-teal-500",
  cross_correlation: "bg-violet-500",
  network_sparcc: "bg-lime-500",
  report_generator: "bg-slate-500",
};

// ───────────────────────────────────────────────────────────────
// SSE PARSER
// ───────────────────────────────────────────────────────────────

function parseSSE(buffer: string): { events: ExecutionEvent[]; remainder: string } {
  const parts = buffer.split("\n\n");
  const remainder = parts.pop() || "";
  const events: ExecutionEvent[] = [];

  for (const part of parts) {
    const dataMatch = part.match(/^data: (.+)$/m);
    if (dataMatch) {
      try {
        events.push(JSON.parse(dataMatch[1]));
      } catch {
        // ignore parse errors
      }
    }
  }

  return { events, remainder };
}

function extractBestPlot(events: ExecutionEvent[]): PlotlyFigure | undefined {
  for (let i = events.length - 1; i >= 0; i--) {
    const payload = events[i].payload || {};
    // Current executor payload: `plot`; legacy field: `plot_data`.
    if (payload.plot) return payload.plot as PlotlyFigure;
    if (payload.plot_data) return payload.plot_data as PlotlyFigure;
  }
  return undefined;
}

interface ParamCorrection {
  parameter: string;
  from: string | null;
  to: string | null;
  kind: string;
}

interface CorrectionPreview {
  steps: { step: string; module: string; corrections: ParamCorrection[]; refusal: string | null }[];
  n_steps: number;
  n_with_corrections: number;
  n_refused: number;
  not_previewed?: string;
}

/** Ask the executor what it will change in a plan on this session before anything runs. */
async function fetchCorrectionPreview(
  sessionId: string,
  plan: ExecutionPlan
): Promise<CorrectionPreview | undefined> {
  try {
    const res = await fetch("/api/v1/agent/preview", {
      method: "POST",
      headers: { ...authHeaders(), "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId, plan }),
    });
    if (!res.ok) return undefined;
    return (await res.json()) as CorrectionPreview;
  } catch {
    return undefined;
  }
}

/** Corrections and repairs the executor made while a plan ran, read from the step events. */
function correctionsMadeDuringRun(events: ExecutionEvent[] | undefined): { step: string; module: string; corrections: ParamCorrection[]; repairs: ParamCorrection[] }[] {
  const out: { step: string; module: string; corrections: ParamCorrection[]; repairs: ParamCorrection[] }[] = [];
  for (const e of events || []) {
    if (e.event_type !== "step_complete") continue;
    const corrections = (e.payload?.param_corrections || []) as ParamCorrection[];
    const repairs = (e.payload?.param_repairs || []) as ParamCorrection[];
    if (corrections.length || repairs.length) {
      out.push({ step: e.step_id || "", module: (e.payload?.module as string) || "", corrections, repairs });
    }
  }
  return out;
}

function correctionLine(c: ParamCorrection): string {
  const kind = c.kind.replace(/_/g, " ");
  return `\`${c.parameter}\`: ${c.from === null || c.from === undefined || c.from === "" ? "(unset)" : `\`${c.from}\``} → ${c.to ? `\`${c.to}\`` : "nothing"}${kind ? ` (${kind})` : ""}`;
}

/** Every step that emitted a plot, in execution order (newest payload field). */
function extractStepPlots(events: ExecutionEvent[]): { module: string; figure: PlotlyFigure }[] {
  const plots: { module: string; figure: PlotlyFigure }[] = [];
  for (const e of events) {
    if (e.event_type !== "step_complete") continue;
    const figure = (e.payload?.plot || e.payload?.plot_data) as PlotlyFigure | undefined;
    if (figure) plots.push({ module: e.payload?.module || e.step_id || "step", figure });
  }
  return plots;
}

/** Every step that emitted summary statistics, in execution order. */
function extractStepStats(events: ExecutionEvent[]): { module: string; stats: Record<string, unknown> }[] {
  const out: { module: string; stats: Record<string, unknown> }[] = [];
  for (const e of events) {
    if (e.event_type !== "step_complete") continue;
    const stats = (e.payload?.summary?.statistics || e.payload?.statistics) as
      | Record<string, unknown>
      | undefined;
    if (stats && Object.keys(stats).length > 0) {
      out.push({ module: e.payload?.module || e.step_id || "step", stats });
    }
  }
  return out;
}

function extractBestStats(events: ExecutionEvent[]): Record<string, unknown> | undefined {
  for (let i = events.length - 1; i >= 0; i--) {
    const payload = events[i].payload || {};
    // Current executor payload nests scalars under summary.statistics.
    if (payload.summary?.statistics) return payload.summary.statistics as Record<string, unknown>;
    if (payload.statistics) return payload.statistics as Record<string, unknown>;
    if (payload.result_summary) return payload.result_summary as Record<string, unknown>;
  }
  return undefined;
}

/** Statistics card: title + a grid of scalar stats with p-value highlighting. */
function StatsCard({ title, stats }: { title: string; stats: Record<string, unknown> }) {
  return (
    <div className="rounded-lg border border-border bg-white shadow-sm">
      <div className="flex items-center gap-2 border-b border-border px-3 py-2">
        <Table className="h-4 w-4 text-primary" />
        <span className="text-xs font-medium">{title}</span>
      </div>
      <div className="p-3">
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
          {Object.entries(stats).map(([key, value]) => {
            let displayValue: string;
            if (typeof value === "number") {
              displayValue = Math.abs(value) < 0.001 ? value.toExponential(2) : value.toFixed(4);
            } else if (typeof value === "object" && value !== null) {
              displayValue = JSON.stringify(value).slice(0, 30) + "...";
            } else {
              displayValue = String(value);
            }

            const lk = key.toLowerCase();
            const isPValue =
              lk === "p" || lk.includes("pvalue") || lk.includes("p_value") || lk.includes("padj");
            const isSignificant = isPValue && typeof value === "number" && value < 0.05;

            return (
              <div
                key={key}
                className={cn(
                  "rounded-lg p-2",
                  isSignificant ? "bg-green-50 border border-green-200" : "bg-background/50"
                )}
              >
                <p className="text-[10px] uppercase text-muted-foreground truncate">
                  {key.replace(/_/g, " ")}
                </p>
                <p className={cn("text-sm font-semibold", isSignificant && "text-green-700")}>
                  {displayValue}
                  {isSignificant && " ✓"}
                </p>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}

// ───────────────────────────────────────────────────────────────
// COMPONENT
// ───────────────────────────────────────────────────────────────

export function Agent() {
  const navigate = useNavigate();
  const isAuthenticated = !!useAuthStore((s) => s.token);
  const setCurrentStep = useSessionStore((state) => state.setCurrentStep);
  const sessionId = useSessionStore((state) => state.sessionId);
  const setSessionId = useSessionStore((state) => state.setSessionId);

  useEffect(() => {
    setCurrentStep("agent");
  }, [setCurrentStep]);

  const [mode, setMode] = useState<"execute" | "interpret">("execute");

  // Available analysis sessions (e.g. the preloaded classroom demo)
  const [sessions, setSessions] = useState<
    { id: string; name: string; status: string; file_count: number }[]
  >([]);
  const refreshSessions = useCallback(
    () =>
      fetch("/api/v1/sessions", { headers: authHeaders() })
        .then((res) => (res.ok ? res.json() : { sessions: [] }))
        .then((data) => {
          const list = data.sessions || [];
          setSessions(list);
          return list;
        })
        .catch(() => {
          setSessions([]);
          return [];
        }),
    [],
  );
  useEffect(() => {
    refreshSessions().then((list) => {
      // Auto-select the demo session when nothing is selected yet
      if (!sessionId && list.length > 0) {
        const demo = list.find((s: { name: string }) => /demo/i.test(s.name));
        setSessionId((demo || list[0]).id);
      }
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Demo dataset loading: the sample_data/ categories plus two public landmark datasets.
  const [demoLoading, setDemoLoading] = useState<string | null>(null);
  const handleLoadDemo = useCallback(
    async (datasetId: string) => {
      const dataset = DEMO_DATASETS.find((d) => d.id === datasetId);
      if (!dataset || demoLoading) return;
      setDemoLoading(datasetId);
      setMessages((prev) => [
        ...prev,
        {
          id: `demo-load-${Date.now()}`,
          role: "agent",
          content: `⏳ Loading demo dataset "${dataset.label}" (${dataset.files.length} files)…`,
          timestamp: new Date(),
        },
      ]);
      try {
        const newSessionId = await loadDemoDataset(dataset);
        await refreshSessions();
        setSessionId(newSessionId);
        setMessages((prev) => [
          ...prev,
          {
            id: `demo-done-${Date.now()}`,
            role: "agent",
            content:
              `✅ Demo dataset "${dataset.label}" is ready (session: ${dataset.sessionName}).\n` +
              `${dataset.description}\n` +
              `You can now say "run the full pipeline on the demo data", or start from a quick template below.`,
            timestamp: new Date(),
          },
        ]);
      } catch (err) {
        setMessages((prev) => [
          ...prev,
          {
            id: `demo-err-${Date.now()}`,
            role: "system",
            content: `❌ Failed to load demo dataset: ${err instanceof Error ? err.message : "unknown error"}`,
            timestamp: new Date(),
          },
        ]);
      } finally {
        setDemoLoading(null);
      }
    },
    [demoLoading, refreshSessions, setSessionId],
  );

  // Build results dict from analysis history for interpretation
  const analysisHistory = useSessionStore((state) => state.analysisHistory);
  const interpretedResults = useMemo(() => {
    const results: Record<string, { result_data?: Record<string, unknown> }> = {};
    for (const item of analysisHistory) {
      if (item.status === "success" && item.statistics) {
        results[item.type] = { result_data: item.statistics as Record<string, unknown> };
      }
    }
    return results;
  }, [analysisHistory]);

  const [messages, setMessages] = useState<ChatMessage[]>([
    {
      id: "welcome",
      role: "agent",
      content:
        "Hi! I'm the Meta2bAnalyst analysis agent. Describe your goal in one sentence and I will plan and run a complete multi-omics workflow for you.\n\n" +
        "Use the top-right selector to load a demo dataset (Microbiome / Metabolome / Multi-omics / Multi-site Multi-omics, or the public IBD multi-omics and CRC shotgun sets), then try:\n" +
        "• \"Run the full pipeline on the demo data\"\n" +
        "• \"Does community structure change significantly across visits?\"\n" +
        "• \"Screen for differential markers between Day 0 and later visits\"\n" +
        "• \"How are microbes and metabolites associated?\"\n\n" +
        "I will propose an analysis plan first (what each step does and with which parameters). You can click the ✏️ next to a step to edit its parameters before confirming; once confirmed, execution runs automatically and figures are shown inline. You can also start from a quick template below.",
      timestamp: new Date(),
    },
  ]);
  const [input, setInput] = useState("");
  const [isRunning, setIsRunning] = useState(false);
  const [useLlm, setUseLlm] = useState(true);
  // Per-step parameter editing in the plan confirmation card.
  const [paramEdit, setParamEdit] = useState<{
    msgId: string;
    stepId: string;
    draft: string;
    error?: string;
  } | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const paperInputRef = useRef<HTMLInputElement>(null);
  // Tracks which plan cards have already filed their unmatched analyses as
  // feature requests (keyed by message id); "error" marks a failed submit.
  const [featureRequestState, setFeatureRequestState] = useState<Record<string, "sent" | "sending" | "error">>({});

  /** File the unmatched analyses of a paper-derived plan as feature requests
   *  so the module roadmap follows real user demand. */
  const submitFeatureRequests = useCallback(
    async (msgId: string, analyses: string[]) => {
      if (!analyses.length || featureRequestState[msgId] === "sending" || featureRequestState[msgId] === "sent") return;
      setFeatureRequestState((prev) => ({ ...prev, [msgId]: "sending" }));
      try {
        const res = await fetch("/api/v1/agent/feature-requests", {
          method: "POST",
          headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({
            analyses: analyses.map((name) => ({ name })),
            source: "paper2agent",
            session_id: sessionId,
          }),
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        setFeatureRequestState((prev) => ({ ...prev, [msgId]: "sent" }));
      } catch {
        setFeatureRequestState((prev) => ({ ...prev, [msgId]: "error" }));
      }
    },
    [featureRequestState, sessionId]
  );

  // Auto-scroll to bottom
  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [messages]);

  // Cleanup SSE on unmount
  useEffect(() => {
    return () => {
      if (abortRef.current) {
        abortRef.current.abort();
      }
    };
  }, []);

  const executePlan = useCallback(
    async (planData: ExecutionPlan, agentMsgId: string) => {
      abortRef.current = new AbortController();
      try {
        // Execute with POST-based SSE
        const execRes = await fetch("/api/v1/agent/execute", {
          method: "POST",
          headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ session_id: sessionId, plan: planData }),
          signal: abortRef.current.signal,
        });

        if (!execRes.ok) {
          const err = await execRes.json();
          throw new Error(err.detail || "Execution failed");
        }

        if (!execRes.body) {
          throw new Error("No response stream available");
        }

        const reader = execRes.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        const allEvents: ExecutionEvent[] = [];

        while (true) {
          const { done, value } = await reader.read();
          if (done) break;

          buffer += decoder.decode(value, { stream: true });
          const { events, remainder } = parseSSE(buffer);
          buffer = remainder;

          if (events.length > 0) {
            allEvents.push(...events);
            setMessages((prev) =>
              prev.map((m) =>
                m.id === agentMsgId ? { ...m, events: [...(m.events || []), ...events] } : m
              )
            );
          }
        }

        // Finalize message
        const completed = allEvents.filter((e) => e.event_type === "step_complete").length;
        const failed = allEvents.filter((e) => e.event_type === "step_error").length;
        const plots = extractStepPlots(allEvents);
        const stepStats = extractStepStats(allEvents);
        const plotData = plots.length > 0 ? undefined : extractBestPlot(allEvents);
        const stats = stepStats.length > 0 ? undefined : extractBestStats(allEvents);

        setMessages((prev) =>
          prev.map((m) =>
            m.id === agentMsgId
              ? {
                  ...m,
                  content:
                    m.content +
                    `\n\n---\n✅ **Completed**: ${completed} steps | ❌ **Failed**: ${failed} steps`,
                  plotData,
                  plots,
                  stepStats,
                  stats,
                }
              : m
          )
        );
      } catch (err) {
        if (err instanceof Error && err.name === "AbortError") return;
        const errorMsg = err instanceof Error ? err.message : "Analysis failed";
        setMessages((prev) => [
          ...prev,
          {
            id: `error-${Date.now()}`,
            role: "system",
            content: `❌ Error: ${errorMsg}`,
            timestamp: new Date(),
          },
        ]);
      } finally {
        setIsRunning(false);
        abortRef.current = null;
      }
    },
    [sessionId]
  );

  /** Attach a proposed plan to the chat and wait for explicit confirmation.
   *  Every plan from the natural-language planner or from a paper is shown with what the executor will
   *  change in it and which steps it will refuse on this session, read from the executor before the
   *  user confirms (playbooks already show their column resolution). */
  const proposePlan = useCallback((planData: ExecutionPlan, extra?: Partial<ChatMessage>) => {
    const agentMsg: ChatMessage = {
      id: `agent-${Date.now()}`,
      role: "agent",
      content:
        planData.clarification_needed
          ? `⚠️ ${planData.notes[0] || "I could not determine which analysis you want."}\n\n` +
            (planData.notes[1] || "Please rephrase with a specific goal.")
          : `Proposed plan: **${planData.n_steps} steps** (${planData.estimated_time}). ` +
            `Review the steps below, then confirm to run:`,
      timestamp: new Date(),
      plan: planData.clarification_needed ? undefined : planData,
      pendingConfirmation: !planData.clarification_needed,
      events: [],
      ...extra,
    };
    setMessages((prev) => [...prev, agentMsg]);
    setIsRunning(false);
    if (planData.clarification_needed || !sessionId || !planData.n_steps) return;
    const msgId = agentMsg.id;
    void fetchCorrectionPreview(sessionId, planData).then((preview) => {
      if (!preview) return;
      setMessages((prev) => prev.map((m) => (m.id === msgId ? { ...m, preview } : m)));
    });
  }, [sessionId]);

  const confirmPlan = useCallback(
    (msgId: string) => {
      const msg = messages.find((m) => m.id === msgId);
      if (!msg?.plan || isRunning) return;
      setMessages((prev) =>
        prev.map((m) =>
          m.id === msgId
            ? { ...m, pendingConfirmation: false, content: m.content.replace("Review the steps below, then confirm to run:", "Executing:") }
            : m
        )
      );
      setIsRunning(true);
      executePlan(msg.plan, msgId);
    },
    [messages, isRunning, executePlan]
  );

  const cancelPlan = useCallback((msgId: string) => {
    setMessages((prev) =>
      prev.map((m) =>
        m.id === msgId
          ? { ...m, pendingConfirmation: false, plan: undefined, content: m.content + "\n\n🚫 Cancelled — plan was not executed." }
          : m
      )
    );
  }, []);

  /** Apply an edited params JSON to a plan step awaiting confirmation. */
  const applyParamEdit = useCallback(() => {
    if (!paramEdit) return;
    let parsed: Record<string, any>;
    try {
      parsed = JSON.parse(paramEdit.draft.trim() || "{}");
      if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
        throw new Error("params must be a JSON object");
      }
    } catch (err) {
      setParamEdit({
        ...paramEdit,
        error: `Invalid JSON: ${err instanceof Error ? err.message : String(err)}`,
      });
      return;
    }
    const { msgId, stepId } = paramEdit;
    setMessages((prev) =>
      prev.map((m) => {
        if (m.id !== msgId || !m.plan) return m;
        const idx = m.plan.steps.findIndex((s) => s.id === stepId);
        if (idx < 0) return m;
        const steps = m.plan.steps.map((s, i) => (i === idx ? { ...s, params: parsed } : s));
        const explanation = m.plan.explanation
          ? {
              ...m.plan.explanation,
              steps: m.plan.explanation.steps.map((s, i) =>
                i === idx ? { ...s, parameters: JSON.stringify(parsed) } : s
              ),
            }
          : m.plan.explanation;
        return { ...m, plan: { ...m.plan, steps, explanation } };
      })
    );
    setParamEdit(null);
  }, [paramEdit]);

  const sendMessage = useCallback(
    async (query: string) => {
      if (!query.trim() || isRunning || !sessionId) return;

      const userMsg: ChatMessage = {
        id: `user-${Date.now()}`,
        role: "user",
        content: query,
        timestamp: new Date(),
      };
      setMessages((prev) => [...prev, userMsg]);
      setInput("");
      setIsRunning(true);

      abortRef.current = new AbortController();

      try {
        // Step 1: Get plan (with explanation so the user can review it)
        const planRes = await fetch("/api/v1/agent/plan", {
          method: "POST",
          headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ query, session_id: sessionId, use_llm: useLlm, explain: true }),
          signal: abortRef.current.signal,
        });

        if (!planRes.ok) {
          const err = await planRes.json();
          throw new Error(err.detail || "Planning failed");
        }

        const planData: ExecutionPlan = await planRes.json();

        // Step 2: propose and wait for the user to confirm before executing.
        // Clarification plans carry no executable plan; their candidate
        // suggestions ride on the message itself so they stay clickable.
        proposePlan(
          planData,
          planData.clarification_needed ? { suggestions: planData.suggestions || [] } : undefined
        );
      } catch (err) {
        if (err instanceof Error && err.name === "AbortError") return;
        const errorMsg = err instanceof Error ? err.message : "Planning failed";
        setMessages((prev) => [
          ...prev,
          {
            id: `error-${Date.now()}`,
            role: "system",
            content: `❌ Error: ${errorMsg}`,
            timestamp: new Date(),
          },
        ]);
        setIsRunning(false);
      }
    },
    [isRunning, sessionId, useLlm, proposePlan]
  );

  /** Upload a paper PDF; the backend reconstructs its analysis workflow as a
   *  proposed plan the user can confirm. */
  const handlePaperUpload = useCallback(
    async (file: File) => {
      if (isRunning || !sessionId) return;
      setMessages((prev) => [
        ...prev,
        { id: `user-${Date.now()}`, role: "user", content: `📄 Reproduce analysis from paper: ${file.name}`, timestamp: new Date() },
      ]);
      setIsRunning(true);
      try {
        const form = new FormData();
        form.append("file", file);
        const res = await fetch("/api/v1/agent/plan-from-paper", { method: "POST", headers: authHeaders(), body: form });
        if (!res.ok) {
          const err = await res.json();
          throw new Error(err.detail || "Paper analysis failed");
        }
        const data = await res.json();
        const planData: ExecutionPlan = {
          ...data.plan,
          explanation: data.explanation,
        };
        const extra: Partial<ChatMessage> = {
          unmatchedAnalyses: data.unmatched_analyses || [],
          llmCostEstimate: data.llm_cost_estimate || undefined,
        };
        // plan_provenance === "saved_plan": the LLM was unavailable, so the
        // backend served its stored plan for this paper instead of a fresh
        // reading of the uploaded file. The user must see which one this is.
        // (Plain text: the chat renders message content without markdown.)
        const saved = data.saved_plan;
        // built_with names the model and the registry the plan was read with: a saved plan
        // predates modules of the current registry, and the user should see that before confirming
        const bw = data.built_with as
          | { kind: string; model: string | null; on: string | null; registry_modules: number | null; registry_modules_now: number }
          | undefined;
        const builtLine = bw
          ? bw.kind === "saved plan"
            ? `Built ${bw.model ? `with ${bw.model}` : "without a recorded model"} on ${bw.on} from the registry of that date; ` +
              `this deployment's registry holds ${bw.registry_modules_now} modules, and modules added since are not in the plan. `
            : `Read by ${bw.model ?? "the configured language model"} on ${bw.on} under this deployment's registry of ${bw.registry_modules} modules. `
          : "";
        if (data.plan_provenance === "saved_plan" && saved) {
          extra.content =
            `📁 Saved plan — the LLM could not read the paper this time (${saved.reason}), ` +
            `so this is the platform's stored plan for ${saved.citation} (saved ${saved.saved}, ` +
            `matched by ${saved.matched_by}), not a fresh reading of the uploaded file. ` +
            builtLine +
            `${planData.n_steps} steps (${planData.estimated_time}). ` +
            `Review the steps below, then confirm to run:`;
        } else if (builtLine) {
          extra.content =
            `📄 ${builtLine}` +
            `Proposed plan: **${planData.n_steps} steps** (${planData.estimated_time}). ` +
            `Review the steps below, then confirm to run:`;
        }
        proposePlan(planData, extra);
      } catch (err) {
        const errorMsg = err instanceof Error ? err.message : "Paper analysis failed";
        setMessages((prev) => [
          ...prev,
          { id: `error-${Date.now()}`, role: "system", content: `❌ Error: ${errorMsg}`, timestamp: new Date() },
        ]);
        setIsRunning(false);
      }
    },
    [isRunning, sessionId, proposePlan]
  );

  // ── Playbook picker: card -> column mapping -> confirmed plan ──
  const [playbookOpen, setPlaybookOpen] = useState(false);
  const [playbooks, setPlaybooks] = useState<Playbook[] | null>(null);
  const [selectedPlaybook, setSelectedPlaybook] = useState<Playbook | null>(null);
  const [roleMapping, setRoleMapping] = useState<Record<string, string>>({});
  const [metadataColumns, setMetadataColumns] = useState<MetadataColumnInfo[]>([]);
  const [playbookError, setPlaybookError] = useState<string | null>(null);
  const [playbookBusy, setPlaybookBusy] = useState(false);

  const openPlaybooks = useCallback(async () => {
    if (!sessionId) return;
    setPlaybookOpen(true);
    setSelectedPlaybook(null);
    setRoleMapping({});
    setPlaybookError(null);
    try {
      if (!playbooks) {
        const res = await fetch("/api/v1/agent/playbooks", { headers: authHeaders() });
        if (!res.ok) throw new Error("Failed to load playbooks");
        const data = await res.json();
        setPlaybooks(data.playbooks || []);
      }
      const colRes = await fetch(`/api/v1/sessions/${sessionId}/metadata/columns`, { headers: authHeaders() });
      if (colRes.ok) {
        const colData = await colRes.json();
        setMetadataColumns(colData.columns || []);
      } else {
        setMetadataColumns([]);
      }
    } catch (err) {
      setPlaybookError(err instanceof Error ? err.message : "Failed to load playbooks");
    }
  }, [sessionId, playbooks]);

  /** Instantiate the selected playbook and propose the plan in chat. */
  const instantiatePlaybook = useCallback(async () => {
    if (!selectedPlaybook || !sessionId || playbookBusy) return;
    setPlaybookBusy(true);
    setPlaybookError(null);
    try {
      const mapping: Record<string, string> = {};
      for (const [role, value] of Object.entries(roleMapping)) {
        if (value) mapping[role] = value;
      }
      const res = await fetch(`/api/v1/agent/playbooks/${selectedPlaybook.id}/instantiate`, {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ session_id: sessionId, column_mapping: mapping }),
      });
      if (!res.ok) {
        const err = await res.json();
        throw new Error(err.detail || "Playbook instantiation failed");
      }
      const data = await res.json();
      const planData: ExecutionPlan = {
        ...data.plan,
        explanation: data.explanation,
      };
      // Disclose how the template met the data, like paper2agent's corrections.
      const corrections = (data.corrections || []) as { role: string; to: string; kind: string }[];
      const correctionText = corrections.length
        ? "\n\nColumn resolution: " + corrections.map((c) => `\`${c.role}\` → \`${c.to}\``).join(", ")
        : "";
      setPlaybookOpen(false);
      setMessages((prev) => [
        ...prev,
        { id: `user-${Date.now()}`, role: "user", content: `📚 Start from playbook: ${selectedPlaybook.title}`, timestamp: new Date() },
      ]);
      proposePlan(planData, {
        content:
          `Playbook **${selectedPlaybook.title}** instantiated: **${planData.n_steps} steps**. ` +
          `Review the steps below, then confirm to run:${correctionText}`,
      });
    } catch (err) {
      setPlaybookError(err instanceof Error ? err.message : "Playbook instantiation failed");
    } finally {
      setPlaybookBusy(false);
    }
  }, [selectedPlaybook, sessionId, roleMapping, playbookBusy, proposePlan]);

  /** Levels of the column chosen for the group/time role (for reference-level selects). */
  const referenceLevelOptions = useMemo(() => {
    if (!selectedPlaybook) return [] as string[];
    const groupRole = roleMapping.group_column || roleMapping.time_column;
    const col = metadataColumns.find((c) => c.name === groupRole);
    return col?.values || [];
  }, [selectedPlaybook, roleMapping, metadataColumns]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    sendMessage(input);
  };

  const handleTemplateClick = (query: string) => {
    sendMessage(query);
  };

  // Progress calculation
  const getProgress = (msg: ChatMessage) => {
    if (!msg.plan || !msg.events) return 0;
    const completed = msg.events.filter((e) => e.event_type === "step_complete").length;
    const failed = msg.events.filter((e) => e.event_type === "step_error").length;
    const total = msg.plan.n_steps;
    return total > 0 ? Math.round(((completed + failed) / total) * 100) : 0;
  };

  const isNoSession = !sessionId;

  return (
    <div className="flex h-[calc(100vh-4rem)] flex-col">
      {/* Header */}
      <div className="border-b bg-card px-6 py-4">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-primary/10">
            <Bot className="h-5 w-5 text-primary" />
          </div>
          <div>
            <h1 className="text-lg font-semibold">Meta2bAnalyst Agent</h1>
            <p className="text-xs text-muted-foreground">
              Intelligent multi-omics analysis orchestration
            </p>
          </div>
          <div className="ml-auto flex items-center gap-2">
            {isAuthenticated && (
            <Select
              value=""
              onValueChange={(v) => {
                if (v) handleLoadDemo(v);
              }}
              disabled={demoLoading !== null}
            >
              <SelectTrigger
                className="h-8 w-64 text-xs"
                data-testid="select-demo-dataset"
                title="Create a new session preloaded with one of the demo datasets"
              >
                <Database className="mr-1.5 h-3.5 w-3.5 shrink-0" />
                <SelectValue
                  placeholder={
                    demoLoading
                      ? "Loading demo dataset…"
                      : `Load demo dataset (${DEMO_DATASETS.length} datasets)…`
                  }
                />
              </SelectTrigger>
              <SelectContent>
                {DEMO_DATASETS.map((d) => (
                  <SelectItem key={d.id} value={d.id}>
                    <span className="flex flex-col items-start">
                      <span>{d.label}</span>
                      <span className="text-[10px] text-muted-foreground">
                        {d.description}
                      </span>
                    </span>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            )}
            <label className="flex items-center gap-1.5 text-xs text-muted-foreground cursor-pointer">
              <Switch checked={useLlm} onCheckedChange={setUseLlm} />
              LLM assist
            </label>
            <Button
              variant="outline"
              size="sm"
              className="gap-1.5"
              disabled={isNoSession || isRunning}
              onClick={() => paperInputRef.current?.click()}
              title="Upload a paper PDF; its analysis workflow is reconstructed as a plan you can confirm"
            >
              <Upload className="h-3.5 w-3.5" />
              Plan from paper
            </Button>
            <input
              ref={paperInputRef}
              type="file"
              accept=".pdf"
              className="hidden"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) handlePaperUpload(f);
                e.target.value = "";
              }}
            />
            <Button
              variant="outline"
              size="sm"
              className="gap-1.5"
              disabled={isNoSession || isRunning}
              onClick={openPlaybooks}
              data-testid="button-playbooks"
              title="Start from a curated study-type playbook (no prompt needed)"
            >
              <BookOpen className="h-3.5 w-3.5" />
              Playbooks
            </Button>
            <Button
              variant={mode === "execute" ? "default" : "outline"}
              size="sm"
              onClick={() => setMode("execute")}
              className="gap-1.5"
            >
              <Sparkles className="h-3.5 w-3.5" />
              Execute
            </Button>
            <Button
              variant={mode === "interpret" ? "default" : "outline"}
              size="sm"
              onClick={() => setMode("interpret")}
              className="gap-1.5"
            >
              <MessageSquare className="h-3.5 w-3.5" />
              Interpret
            </Button>
          </div>
        </div>
      </div>

      {mode === "interpret" ? (
        <AgentChat results={interpretedResults} sessionId={sessionId} />
      ) : (
      <>

      {/* Chat Area */}
      <ScrollArea className="flex-1 px-6 py-4" ref={scrollRef}>
        <div className="mx-auto max-w-4xl space-y-6">
          {messages.map((msg) => (
            <div
              key={msg.id}
              className={cn("flex gap-3", msg.role === "user" ? "justify-end" : "justify-start")}
            >
              {/* Avatar */}
              {msg.role !== "user" && (
                <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-primary/10">
                  {msg.role === "agent" ? (
                    <Bot className="h-4 w-4 text-primary" />
                  ) : (
                    <AlertCircle className="h-4 w-4 text-destructive" />
                  )}
                </div>
              )}

              {/* Message Bubble */}
              <div
                className={cn(
                  "max-w-[80%] rounded-2xl px-4 py-3",
                  msg.role === "user"
                    ? "bg-primary text-primary-foreground"
                    : msg.role === "system"
                    ? "bg-destructive/10 text-destructive"
                    : "bg-muted"
                )}
              >
                <div className="whitespace-pre-wrap text-sm leading-relaxed">{msg.content}</div>

                {/* Clarification: clickable candidate intents */}
                {msg.suggestions && msg.suggestions.length > 0 && (
                  <div className="mt-3 space-y-1.5">
                    <p className="text-xs text-muted-foreground">
                      You may want one of these analyses — click to start:
                    </p>
                    {msg.suggestions.map((s, i) => (
                      <Button
                        key={i}
                        variant="outline"
                        size="sm"
                        className="h-auto w-full justify-start py-1.5 text-left text-xs"
                        onClick={() => sendMessage(s.query)}
                        disabled={isRunning}
                      >
                        {s.label}
                      </Button>
                    ))}
                  </div>
                )}

                {/* Execution Progress */}
                {msg.plan && (
                  <div className="mt-3 space-y-2">
                    {msg.pendingConfirmation ? (
                      <div className="space-y-2">
                        {msg.plan.explanation && (
                          <p className="text-xs text-muted-foreground italic">
                            {msg.plan.explanation.overview}
                          </p>
                        )}
                        <div className="space-y-1.5">
                          {(msg.plan.explanation?.steps ||
                            msg.plan.steps.map((s, i) => ({
                              order: i + 1,
                              id: s.id,
                              module: s.module,
                              what: s.description || "",
                              parameters: s.params ? JSON.stringify(s.params) : "default parameters",
                              inputs: "",
                            } as PlanExplanationStep))
                          ).map((step) => {
                            const planStep = msg.plan?.steps.find((s) => s.id === step.id);
                            const editing = paramEdit?.msgId === msg.id && paramEdit?.stepId === step.id;
                            return (
                            <div key={step.id} className="rounded-md border border-border bg-white/60 px-2.5 py-1.5">
                              <div className="flex items-center gap-2">
                                <Badge variant="outline" className="text-[10px] shrink-0">
                                  {step.order}
                                </Badge>
                                <span className="text-xs font-semibold">{step.module}</span>
                                <Badge variant="secondary" className="text-[10px] ml-auto max-w-[55%] truncate">
                                  {step.parameters}
                                </Badge>
                                <Button
                                  variant="ghost"
                                  size="sm"
                                  className="h-6 w-6 p-0 shrink-0"
                                  title="Edit step parameters (JSON)"
                                  onClick={() =>
                                    editing
                                      ? setParamEdit(null)
                                      : setParamEdit({
                                          msgId: msg.id,
                                          stepId: step.id,
                                          draft: JSON.stringify(planStep?.params || {}, null, 2),
                                        })
                                  }
                                >
                                  <Pencil className="h-3 w-3" />
                                </Button>
                              </div>
                              {step.what && (
                                <p className="mt-1 text-[11px] text-slate-600 leading-snug">{step.what}</p>
                              )}
                              {editing && (
                                <div className="mt-2 space-y-1.5">
                                  <textarea
                                    className="w-full rounded-md border border-border bg-white p-2 font-mono text-[11px] leading-snug"
                                    rows={4}
                                    value={paramEdit.draft}
                                    onChange={(e) => setParamEdit({ ...paramEdit, draft: e.target.value, error: undefined })}
                                  />
                                  {paramEdit.error && (
                                    <p className="text-[11px] text-destructive">{paramEdit.error}</p>
                                  )}
                                  <div className="flex gap-2">
                                    <Button size="sm" className="h-7 text-xs" onClick={applyParamEdit}>
                                      Apply
                                    </Button>
                                    <Button size="sm" variant="outline" className="h-7 text-xs" onClick={() => setParamEdit(null)}>
                                      Cancel
                                    </Button>
                                  </div>
                                </div>
                              )}
                            </div>
                            );
                          })}
                        </div>
                        {msg.preview && (
                          <div className="rounded-md border border-sky-200 bg-sky-50 p-2" data-testid="correction-preview">
                            {msg.preview.n_with_corrections === 0 && msg.preview.n_refused === 0 ? (
                              <p className="text-[11px] text-sky-800">
                                Checked against this session's data: the executor will change nothing and refuse no step.
                              </p>
                            ) : (
                              <>
                                <p className="text-[11px] font-semibold text-sky-800">
                                  Before anything runs, the executor will change {msg.preview.n_with_corrections} step{msg.preview.n_with_corrections === 1 ? "" : "s"}
                                  {msg.preview.n_refused ? ` and refuse ${msg.preview.n_refused} step${msg.preview.n_refused === 1 ? "" : "s"} on this session's data` : ""}:
                                </p>
                                <ul className="mt-0.5 list-disc pl-4 text-[11px] text-sky-800">
                                  {msg.preview.steps.filter((ps) => ps.corrections.length || ps.refusal).map((ps) => (
                                    <li key={ps.step}>
                                      <span className="font-mono">{ps.step}</span> ({ps.module})
                                      {ps.corrections.map((c, i) => (
                                        <span key={i}>; {correctionLine(c)}</span>
                                      ))}
                                      {ps.refusal && <span className="text-red-700">; will be refused: {ps.refusal}</span>}
                                    </li>
                                  ))}
                                </ul>
                                <p className="mt-1 text-[10px] text-sky-700">
                                  A repair, if a step fails inside its module, is made at most once per step and is recorded here when it happens.
                                </p>
                              </>
                            )}
                          </div>
                        )}
                        {msg.unmatchedAnalyses && msg.unmatchedAnalyses.length > 0 && (
                          <div className="rounded-md border border-amber-200 bg-amber-50 p-2">
                            <p className="text-[11px] font-semibold text-amber-800">
                              In the paper but not available on this platform:
                            </p>
                            <ul className="mt-0.5 list-disc pl-4 text-[11px] text-amber-700">
                              {msg.unmatchedAnalyses.map((a, i) => <li key={i}>{a}</li>)}
                            </ul>
                            <div className="mt-1.5 flex items-center gap-2">
                              <p className="text-[11px] text-amber-700">
                                These analyses are not supported yet — you can submit them as feature requests.
                              </p>
                              {featureRequestState[msg.id] === "sent" ? (
                                <span className="text-[11px] font-medium text-green-700">✓ Submitted — thank you!</span>
                              ) : (
                                <Button
                                  size="sm"
                                  variant="outline"
                                  className="h-6 shrink-0 border-amber-300 px-2 text-[11px] text-amber-800 hover:bg-amber-100"
                                  disabled={featureRequestState[msg.id] === "sending"}
                                  onClick={() => submitFeatureRequests(msg.id, msg.unmatchedAnalyses!)}
                                >
                                  {featureRequestState[msg.id] === "sending"
                                    ? "Submitting…"
                                    : featureRequestState[msg.id] === "error"
                                      ? "Retry submission"
                                      : "Submit as feature request"}
                                </Button>
                              )}
                            </div>
                          </div>
                        )}
                        <div className="flex gap-2 pt-1">
                          <Button size="sm" className="gap-1.5" onClick={() => confirmPlan(msg.id)}>
                            <CheckCircle2 className="h-3.5 w-3.5" />
                            Confirm & Run
                          </Button>
                          <Button size="sm" variant="outline" className="gap-1.5" onClick={() => cancelPlan(msg.id)}>
                            <XCircle className="h-3.5 w-3.5" />
                            Cancel
                          </Button>
                        </div>
                      </div>
                    ) : (
                      <>
                        <Progress value={getProgress(msg)} className="h-2" />
                        <div className="flex flex-wrap gap-1.5">
                          {msg.plan.steps.map((step) => {
                            const event = msg.events?.find((e) => e.step_id === step.id);
                            const isComplete = event?.event_type === "step_complete";
                            const isError = event?.event_type === "step_error";
                            return (
                              <Badge
                                key={step.id}
                                variant={isComplete ? "default" : isError ? "destructive" : "outline"}
                                className={cn(
                                  "text-xs",
                                  isComplete && MODULE_COLORS[step.module]
                                    ? `${MODULE_COLORS[step.module]} text-white border-0`
                                    : ""
                                )}
                              >
                                {isComplete && <CheckCircle2 className="mr-1 h-3 w-3" />}
                                {isError && <XCircle className="mr-1 h-3 w-3" />}
                                {step.module}
                              </Badge>
                            );
                          })}
                        </div>
                      </>
                    )}
                  </div>
                )}

                {/* Corrections and repairs the executor made while the plan ran */}
                {correctionsMadeDuringRun(msg.events).length > 0 && (
                  <div className="mt-3 rounded-md border border-border bg-slate-50 p-2" data-testid="run-corrections">
                    <p className="text-[11px] font-semibold">Corrections and repairs made while running:</p>
                    <ul className="mt-0.5 list-disc pl-4 text-[11px] text-slate-700">
                      {correctionsMadeDuringRun(msg.events).map((r) => (
                        <li key={r.step}>
                          <span className="font-mono">{r.step}</span> ({r.module})
                          {r.corrections.map((c, i) => (
                            <span key={`c${i}`}>; corrected {correctionLine(c)}</span>
                          ))}
                          {r.repairs.map((c, i) => (
                            <span key={`r${i}`} className="text-amber-800">; repaired after a failure {correctionLine(c)}</span>
                          ))}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {/* Results — one card per step that produced a figure */}
                {msg.plots && msg.plots.length > 0 && (
                  <div className="mt-4 space-y-3">
                    {msg.plots.map((p, i) => (
                      <div key={`${p.module}-${i}`} className="rounded-lg border border-border bg-white shadow-sm">
                        <div className="flex items-center justify-between border-b border-border px-3 py-2">
                          <div className="flex items-center gap-2">
                            <BarChart3 className="h-4 w-4 text-primary" />
                            <span className="text-xs font-medium">{p.module}</span>
                          </div>
                          <div className="flex gap-1">
                            <Button
                              variant="ghost"
                              size="sm"
                              className="h-7 w-7 p-0"
                              onClick={() => {
                                const dataStr = JSON.stringify(p.figure, null, 2);
                                const blob = new Blob([dataStr], { type: "application/json" });
                                const url = URL.createObjectURL(blob);
                                const a = document.createElement("a");
                                a.href = url;
                                a.download = `plot-${p.module}-${msg.id}.json`;
                                a.click();
                              }}
                            >
                              <Download className="h-3 w-3" />
                            </Button>
                          </div>
                        </div>
                        <div className="h-80 p-2">
                          <PlotlyChart figure={p.figure} className="h-full" />
                        </div>
                      </div>
                    ))}
                  </div>
                )}

                {/* Fallback: single best plot (legacy payloads) */}
                {!msg.plots?.length && msg.plotData && (
                  <div className="mt-4 space-y-3">
                    {/* Plot Card */}
                    <div className="rounded-lg border border-border bg-white shadow-sm">
                      <div className="flex items-center justify-between border-b border-border px-3 py-2">
                        <div className="flex items-center gap-2">
                          <BarChart3 className="h-4 w-4 text-primary" />
                          <span className="text-xs font-medium">Analysis Result</span>
                        </div>
                        <div className="flex gap-1">
                          <Button
                            variant="ghost"
                            size="sm"
                            className="h-7 w-7 p-0"
                            onClick={() => {
                              if (msg.plotData) {
                                const dataStr = JSON.stringify(msg.plotData, null, 2);
                                const blob = new Blob([dataStr], { type: "application/json" });
                                const url = URL.createObjectURL(blob);
                                const a = document.createElement("a");
                                a.href = url;
                                a.download = `plot-${msg.id}.json`;
                                a.click();
                              }
                            }}
                          >
                            <Download className="h-3 w-3" />
                          </Button>
                        </div>
                      </div>
                      <div className="h-80 p-2">
                        <PlotlyChart figure={msg.plotData} className="h-full" />
                      </div>
                    </div>
                  </div>
                )}

                {/* Per-step statistics cards */}
                {msg.stepStats && msg.stepStats.length > 0 && (
                  <div className="mt-3 space-y-3">
                    {msg.stepStats.map((s, i) => (
                      <StatsCard key={`${s.module}-${i}`} title={s.module} stats={s.stats} />
                    ))}
                  </div>
                )}

                {/* Fallback: single statistics summary (legacy payloads) */}
                {!msg.stepStats?.length && msg.stats && (
                  <div className="mt-3">
                    <StatsCard title="Statistics Summary" stats={msg.stats} />
                  </div>
                )}

                {/* Timestamp */}
                <div className="mt-1 text-right">
                  <span className="text-[10px] opacity-50">
                    {msg.timestamp.toLocaleTimeString()}
                  </span>
                </div>
              </div>

              {/* User Avatar */}
              {msg.role === "user" && (
                <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-primary">
                  <User className="h-4 w-4 text-primary-foreground" />
                </div>
              )}
            </div>
          ))}

          {isRunning && (
            <div className="flex items-center gap-2 text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" />
              <span className="text-sm">Executing analysis workflow...</span>
            </div>
          )}
        </div>
      </ScrollArea>

      {/* Input Area */}
      <div className="border-t bg-card px-6 py-4">
        <div className="mx-auto max-w-4xl space-y-4">
          {/* No session warning */}
          {isNoSession && (
            <div className="rounded-lg border border-amber-200 bg-amber-50 p-3">
              <div className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-2 text-sm text-amber-800">
                  <AlertCircle className="h-4 w-4 shrink-0" />
                  <span>
                    {sessions.length > 0
                      ? isAuthenticated
                        ? "Load a demo dataset from the top-right selector, or upload your own data on the Upload page."
                        : "Pick a shared demo session below to explore. Sign in to load fresh demo datasets or upload your own data."
                      : isAuthenticated
                        ? "No analysis session yet. Click Load demo dataset at the top right, or upload your data first."
                        : "No shared demo session is available right now. Sign in to load demo datasets or upload your own data."}
                  </span>
                </div>
                <Button size="sm" onClick={() => navigate("/upload")} className="gap-1 shrink-0">
                  <Upload className="h-3 w-3" />
                  Upload data
                </Button>
              </div>
            </div>
          )}

          {/* Quick Templates */}
          {messages.length <= 1 && !isNoSession && (
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {QUICK_TEMPLATES.map((t) => (
                <Button
                  key={t.id}
                  variant="outline"
                  size="sm"
                  className="h-auto justify-start gap-2 py-2 text-xs"
                  onClick={() => handleTemplateClick(t.query)}
                  disabled={isRunning}
                >
                  {t.icon}
                  <span className="truncate">{t.label}</span>
                  <ChevronRight className="ml-auto h-3 w-3 opacity-50" />
                </Button>
              ))}
            </div>
          )}

          {/* Input Form */}
          <form onSubmit={handleSubmit} className="flex gap-2">
            <Input
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Describe your analysis goal in one sentence, e.g. Does community structure change across visits?"
              className="flex-1"
              disabled={isRunning || isNoSession}
            />
            <Button type="submit" disabled={isRunning || !input.trim() || isNoSession} className="gap-2">
              {isRunning ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}
              {isRunning ? "Running..." : "Send"}
            </Button>
          </form>

          <p className="text-center text-[10px] text-muted-foreground">
            Natural-language queries in English or Chinese; LLM-assisted planning is on by default and falls back
            to built-in rules when off. 20+ analysis modules, parameters auto-filled, plans run only after your confirmation.
          </p>
        </div>
      </div>

      {/* Playbook picker: card grid -> column mapping -> confirmed plan */}
      <Dialog open={playbookOpen} onOpenChange={setPlaybookOpen}>
        <DialogContent className="max-w-2xl max-h-[85vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>
              {selectedPlaybook ? selectedPlaybook.title : "Start from a study-type playbook"}
            </DialogTitle>
            <DialogDescription>
              {selectedPlaybook
                ? "Map the playbook's roles to your metadata columns (leave on Auto to snap automatically), then generate the plan."
                : "Curated analysis workflows per study type. No prompt needed — pick the design that matches your study."}
            </DialogDescription>
          </DialogHeader>

          {playbookError && (
            <div className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive">
              {playbookError}
            </div>
          )}

          {!selectedPlaybook ? (
            <div className="grid gap-3 sm:grid-cols-2">
              {(playbooks || []).map((pb) => (
                <button
                  key={pb.id}
                  type="button"
                  data-testid={`playbook-card-${pb.id}`}
                  onClick={() => { setSelectedPlaybook(pb); setRoleMapping({}); setPlaybookError(null); }}
                  className="rounded-lg border border-border bg-card p-3 text-left transition hover:border-primary hover:shadow-sm"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-semibold">{pb.title}</span>
                    <Badge variant="secondary" className="shrink-0 text-[10px]">{pb.n_steps} steps</Badge>
                  </div>
                  <p className="mt-0.5 text-[11px] text-muted-foreground">{pb.title_en}</p>
                  <p className="mt-1.5 line-clamp-3 text-xs leading-snug">{pb.description}</p>
                  <div className="mt-2 flex flex-wrap gap-1">
                    {pb.required_data.map((d) => (
                      <Badge key={d} variant="outline" className="text-[10px]">{d}</Badge>
                    ))}
                    {Object.keys(pb.required_columns).map((r) => (
                      <Badge key={r} variant="outline" className="text-[10px] border-amber-300 text-amber-700">
                        needs: {r}
                      </Badge>
                    ))}
                  </div>
                </button>
              ))}
              {playbooks && playbooks.length === 0 && (
                <p className="col-span-2 text-sm text-muted-foreground">No playbooks available.</p>
              )}
            </div>
          ) : (
            <div className="space-y-4">
              <div className="rounded-md bg-muted px-3 py-2 text-xs">
                <p className="font-medium">{selectedPlaybook.title_en}</p>
                <p className="mt-1 text-muted-foreground">{selectedPlaybook.description}</p>
                <p className="mt-1 text-[11px] text-muted-foreground">
                  Archetype: {selectedPlaybook.article_archetype}
                </p>
              </div>

              <div className="space-y-3">
                {Object.entries(selectedPlaybook.required_columns).map(([role, desc]) => (
                  <div key={role} className="space-y-1">
                    <label className="text-xs font-medium">
                      {role} <span className="text-destructive">*</span>
                      <span className="ml-1 font-normal text-muted-foreground">{desc}</span>
                    </label>
                    <Select
                      value={roleMapping[role] || "__auto__"}
                      onValueChange={(v) => setRoleMapping((m) => ({ ...m, [role]: v === "__auto__" ? "" : v }))}
                    >
                      <SelectTrigger className="h-8 text-xs" data-testid={`map-${role}`}>
                        <SelectValue placeholder="Auto (snap by name)" />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="__auto__">Auto (snap by name)</SelectItem>
                        {metadataColumns.map((c) => (
                          <SelectItem key={c.name} value={c.name}>{c.name}</SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                ))}
                {Object.entries(selectedPlaybook.optional_columns).map(([role, desc]) => (
                  <div key={role} className="space-y-1">
                    <label className="text-xs font-medium">
                      {role}
                      <span className="ml-1 font-normal text-muted-foreground">{desc}</span>
                    </label>
                    <Select
                      value={roleMapping[role] || "__auto__"}
                      onValueChange={(v) => setRoleMapping((m) => ({ ...m, [role]: v === "__auto__" ? "" : v }))}
                    >
                      <SelectTrigger className="h-8 text-xs" data-testid={`map-${role}`}>
                        <SelectValue placeholder={LEVEL_ROLES.has(role) ? "Auto (first level)" : "Auto (snap by name)"} />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="__auto__">
                          {LEVEL_ROLES.has(role) ? "Auto (first level)" : "Auto (snap by name)"}
                        </SelectItem>
                        {(LEVEL_ROLES.has(role) ? referenceLevelOptions : metadataColumns.map((c) => c.name)).map((v) => (
                          <SelectItem key={v} value={v}>{v}</SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                ))}
              </div>

              {metadataColumns.length === 0 && (
                <p className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-[11px] text-amber-800">
                  This session has no readable metadata yet — the playbook needs metadata columns to map onto.
                  Upload metadata first, or the instantiate step will fail.
                </p>
              )}

              <div className="flex items-center justify-between pt-1">
                <Button variant="ghost" size="sm" onClick={() => { setSelectedPlaybook(null); setPlaybookError(null); }}>
                  ← Back
                </Button>
                <Button
                  size="sm"
                  className="gap-1.5"
                  disabled={playbookBusy}
                  onClick={instantiatePlaybook}
                  data-testid="button-instantiate-playbook"
                >
                  {playbookBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
                  Generate plan
                </Button>
              </div>
            </div>
          )}
        </DialogContent>
      </Dialog>
      </>
      )}
    </div>
  );
}

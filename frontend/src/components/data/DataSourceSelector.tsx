/**
 * DataSourceSelector — shared data-entry component for analysis modules.
 *
 * One implementation of the data chain (type selection → upload → session),
 * embedded per module instead of every page wiring its own upload flow
 * (docs/data-source-selector-design.md). Four sources:
 *
 *   current session | upload now | example data | my library (phase 2)
 *
 * The upload tab asks "what kind of data is this?" FIRST — the answer is the
 * file_type sent to the backend, so metabolome/strain tables no longer ride
 * the generic TSV/CSV path with a guessed label. Filename heuristics only
 * pre-select the per-file badge, which the user can correct.
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import { useDropzone } from "react-dropzone";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Select, SelectTrigger, SelectValue, SelectContent, SelectItem } from "@/components/ui/select";
import { Checkbox } from "@/components/ui/checkbox";
import { Progress } from "@/components/ui/progress";
import { Loader2, UploadCloud, Database, FlaskConical, FolderOpen, X, Pencil, Trash2 } from "lucide-react";
import { Input } from "@/components/ui/input";
import { api, createSession, listAllSessions, uploadFile } from "@/utils/api";
import { useAuthStore } from "@/stores/authStore";
import { DEMO_DATASETS, loadDemoDataset, type DemoDataset } from "@/lib/demoDatasets";
import { useSessionStore } from "@/stores/sessionStore";
import { cn } from "@/lib/utils";

export type DataType = "microbiome" | "metabolome" | "strain" | "function" | "metadata" | "taxonomy";

export interface FileRequirement {
  type: DataType;
  label: string;
  required: boolean;
  formats?: string[];
}

export interface DataSourceSelectorProps {
  /** What this module needs; drives defaults and the readiness check. */
  requires: FileRequirement[];
  sessionId: string | null;
  /** Fired when a session with satisfactory data exists (new or confirmed). */
  onSessionReady: (sessionId: string, files: { name: string; type: string }[]) => void;
  /** inline: borderless embed inside a module page (default panel). */
  variant?: "panel" | "inline";
}

interface StagedFile {
  id: string;
  file: File;
  type: DataType;
}

interface SessionFile {
  file_id: number;
  file_type: string;
  original_name: string;
  file_size: number;
  row_count: number | null;
}

/** What went wrong, in the server's words when it said something: a refused
 *  upload explains itself in `detail`, which axios otherwise hides behind
 *  "Request failed with status code 422". */
function errorText(err: unknown): string {
  const detail = (err as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail;
  if (typeof detail === "string" && detail.trim()) return detail;
  return err instanceof Error ? err.message : String(err);
}

const DATA_TYPES: Record<DataType, { label: string; hint: string; formats: string[] }> = {
  microbiome: {
    label: "Microbiome abundance table",
    hint: "genus/species-level table (any pipeline or generic)",
    formats: [".csv", ".tsv", ".txt", ".biom", ".shared"],
  },
  metabolome: { label: "Metabolome abundance table", hint: "metabolites × samples matrix", formats: [".csv", ".tsv", ".txt"] },
  strain: { label: "Strain abundance table", hint: "Strain2bScan output / Tag2bMap mapping", formats: [".csv", ".tsv"] },
  function: { label: "Functional gene table", hint: "functional gene abundance table", formats: [".csv", ".tsv"] },
  metadata: { label: "Grouping metadata", hint: "sample IDs + grouping/phenotype variables", formats: [".csv", ".tsv", ".txt"] },
  taxonomy: { label: "Taxonomy table", hint: "feature → taxonomic annotation", formats: [".csv", ".tsv"] },
};

const TYPE_BADGE: Record<DataType, string> = {
  microbiome: "bg-teal-100 text-teal-800",
  metabolome: "bg-violet-100 text-violet-800",
  strain: "bg-amber-100 text-amber-800",
  function: "bg-sky-100 text-sky-800",
  metadata: "bg-slate-200 text-slate-800",
  taxonomy: "bg-rose-100 text-rose-800",
};

/** Filename heuristic — ONLY a badge default, never a silent decision. */
function guessType(name: string): DataType | null {
  const lower = name.toLowerCase();
  if (lower.includes("metadata") || lower.includes("sample")) return "metadata";
  if (lower.includes("taxonomy")) return "taxonomy";
  if (lower.includes("strain") || lower.includes("2bscan") || lower.includes("tag2bmap")) return "strain";
  if (lower.includes("metabol") || lower.includes("lcms")) return "metabolome";
  if (lower.includes("humann") || lower.includes("pathabundance")) return "function";
  if (lower.includes("metaphlan") || lower.includes("otu") || lower.includes("asv")) return "microbiome";
  return null;
}

const MICROBIOME_PIPELINES = [
  { id: "generic", label: "Generic TSV/CSV" },
  { id: "2brad-m", label: "2bRAD-M" },
  { id: "qiime", label: "QIIME 2 / BIOM" },
  { id: "mothur", label: "Mothur" },
  { id: "metaphlan", label: "MetaPhlAn" },
  { id: "humann3", label: "HUMAnN3" },
];

/** Per-pipeline example files (served from /examples/) — keeps the old
 *  standalone Upload page's "Use Example Data" capability inside the shell. */
const PIPELINE_EXAMPLES: Record<string, { name: string; type: DataType }[]> = {
  "2brad-m": [
    { name: "2brad_m_species.csv", type: "microbiome" },
    { name: "metadata_gut.csv", type: "metadata" },
    { name: "2brad_m_function.csv", type: "function" },
  ],
  qiime: [
    { name: "qiime_feature_table.biom", type: "microbiome" },
    { name: "qiime_metadata.csv", type: "metadata" },
  ],
  mothur: [
    { name: "mothur_otu_table.shared", type: "microbiome" },
    { name: "mothur_otu_taxonomy.taxonomy", type: "taxonomy" },
    { name: "mothur_metadata.csv", type: "metadata" },
  ],
  metaphlan: [
    { name: "metaphlan_abundance.tsv", type: "microbiome" },
    { name: "metaphlan_metadata.tsv", type: "metadata" },
  ],
  humann3: [
    { name: "humann3_pathabundance.tsv", type: "function" },
    { name: "humann3_metadata.tsv", type: "metadata" },
  ],
};

/** Backend file_type values that satisfy each DataType requirement.
 *  The upload API stores the canonical types (feature_table, biom, shared,
 *  metaphlan, humann3, normalized_*), while the selector requirements speak
 *  in DataType terms — without this alias map a session holding a perfectly
 *  valid feature_table was reported as "Missing: Microbiome abundance table". */
const TYPE_ALIASES: Record<DataType, string[]> = {
  microbiome: ["microbiome", "feature_table", "biom", "shared", "filtered_feature_table", "metaphlan"],
  metabolome: ["metabolome"],
  strain: ["strain"],
  function: ["function", "humann3"],
  metadata: ["metadata"],
  taxonomy: ["taxonomy"],
};

function typeSatisfied(types: string[], want: DataType): boolean {
  const aliases = TYPE_ALIASES[want] ?? [want];
  return types.some((t) => aliases.includes(t) || (want === "microbiome" && t.startsWith("normalized_")));
}

function requirementsMet(types: string[], requires: FileRequirement[]): boolean {
  return requires.filter((r) => r.required).every((r) => typeSatisfied(types, r.type as DataType));
}

export function DataSourceSelector({ requires, sessionId, onSessionReady, variant = "panel" }: DataSourceSelectorProps) {
  const setStoreSessionId = useSessionStore((s) => s.setSessionId);
  const token = useAuthStore((s) => s.token);
  const [source, setSource] = useState<"current" | "upload" | "demo" | "mine">(sessionId ? "current" : "upload");

  // ── my data (previous sessions) ─────────────────────────────────────────
  interface SessionSummary {
    id: string;
    name: string;
    created_at: string;
    file_count: number;
  }
  const [mySessions, setMySessions] = useState<SessionSummary[] | null>(null);
  const [mineLoading, setMineLoading] = useState(false);
  const [mineError, setMineError] = useState<string | null>(null);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameValue, setRenameValue] = useState("");

  const refreshMySessions = useCallback(() => {
    if (!token) return;
    setMineLoading(true);
    // every page of the list: one page read once left a dataset created after the account's first
    // hundred unselectable here (e2e/my_data_paging.spec.ts)
    listAllSessions<SessionSummary>()
      .then(setMySessions)
      .catch(() => setMineError("Failed to load the dataset list"))
      .finally(() => setMineLoading(false));
  }, [token]);

  useEffect(() => {
    if (source === "mine" && mySessions === null && !mineLoading) refreshMySessions();
  }, [source, mySessions, mineLoading, refreshMySessions]);

  const handleSelectMine = async (sid: string) => {
    try {
      const r = await api.get(`/sessions/${sid}/files`);
      const files: { name: string; type: string }[] = (r.data?.files ?? []).map(
        (f: { original_name: string; file_type: string }) => ({ name: f.original_name, type: f.file_type })
      );
      setStoreSessionId(sid);
      onSessionReady(sid, files);
      setSessionFiles(null);
      setSource("current");
    } catch {
      setMineError("Failed to read this dataset's file details");
    }
  };

  const handleRename = async (sid: string) => {
    const name = renameValue.trim();
    if (!name) { setRenamingId(null); return; }
    try {
      await api.put(`/sessions/${sid}`, { name });
      setMySessions((prev) => (prev ?? []).map((s) => (s.id === sid ? { ...s, name } : s)));
    } catch {
      setMineError("Rename failed");
    } finally {
      setRenamingId(null);
    }
  };

  const handleDelete = async (sid: string) => {
    if (!window.confirm("Delete this dataset? Its uploaded files and analysis results will be removed as well.")) return;
    try {
      await api.delete(`/sessions/${sid}`);
      setMySessions((prev) => (prev ?? []).filter((s) => s.id !== sid));
      if (sessionId === sid) setStoreSessionId(null);
    } catch {
      setMineError("Delete failed (the session may be in use by a running analysis)");
    }
  };

  // ── current-session listing ─────────────────────────────────────────────
  const [sessionFiles, setSessionFiles] = useState<SessionFile[] | null>(null);
  const [filesLoading, setFilesLoading] = useState(false);

  useEffect(() => {
    if (source !== "current" || !sessionId) return;
    let cancelled = false;
    setFilesLoading(true);
    api
      .get(`/sessions/${sessionId}/files`)
      .then((r) => { if (!cancelled) setSessionFiles(r.data?.files ?? []); })
      .catch(() => { if (!cancelled) setSessionFiles([]); })
      .finally(() => { if (!cancelled) setFilesLoading(false); });
    return () => { cancelled = true; };
  }, [source, sessionId]);

  // ── upload tab state ────────────────────────────────────────────────────
  const defaultTypes = useMemo(
    () => Array.from(new Set(requires.map((r) => r.type))),
    [requires]
  );
  const [selectedTypes, setSelectedTypes] = useState<DataType[]>(defaultTypes);
  const [pipeline, setPipeline] = useState("generic");
  const [staged, setStaged] = useState<StagedFile[]>([]);
  const [datasetName, setDatasetName] = useState("");
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [uploadProgress, setUploadProgress] = useState<{ done: number; total: number } | null>(null);

  const acceptExtensions = useMemo(() => {
    const exts = new Set<string>();
    selectedTypes.forEach((t) => DATA_TYPES[t].formats.forEach((f) => exts.add(f)));
    return { "application/octet-stream": Array.from(exts), "text/csv": [".csv"], "text/tab-separated-values": [".tsv", ".txt"] };
  }, [selectedTypes]);

  const onDrop = useCallback(
    (accepted: File[]) => {
      const primary = selectedTypes[0] ?? "microbiome";
      setStaged((prev) => [
        ...prev,
        ...accepted.map((file) => {
          const guessed = guessType(file.name);
          // Only honour the guess when it is one of the types the user said
          // these files are; otherwise the explicit selection wins.
          const type = guessed && selectedTypes.includes(guessed) ? guessed : primary;
          return { id: `${file.name}-${file.size}-${Math.random().toString(36).slice(2, 8)}`, file, type };
        }),
      ]);
      setUploadError(null);
    },
    [selectedTypes]
  );

  const { getRootProps, getInputProps, isDragActive } = useDropzone({ onDrop, accept: acceptExtensions });

  /** Fetch the selected pipeline's example files from /examples/ and stage
   *  them with their intended types (explicit, not filename-guessed). */
  const [loadingExamples, setLoadingExamples] = useState(false);
  const stagePipelineExamples = async () => {
    const examples = PIPELINE_EXAMPLES[pipeline];
    if (!examples) return;
    setLoadingExamples(true);
    setUploadError(null);
    try {
      const staged_new: StagedFile[] = [];
      for (const ex of examples) {
        const resp = await fetch(`/examples/${encodeURIComponent(ex.name)}`);
        if (!resp.ok) throw new Error(`Example file ${ex.name} failed to load (HTTP ${resp.status})`);
        const blob = await resp.blob();
        staged_new.push({
          id: `${ex.name}-${Math.random().toString(36).slice(2, 8)}`,
          file: new File([blob], ex.name, { type: blob.type || "application/octet-stream" }),
          type: ex.type,
        });
      }
      // Make sure the example's types are selectable/visible in step ①.
      setSelectedTypes((prev) => Array.from(new Set([...prev, ...examples.map((e) => e.type)])));
      setStaged((prev) => [...prev, ...staged_new]);
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      setUploadError(`Example files failed to load: ${message}`);
    } finally {
      setLoadingExamples(false);
    }
  };

  const stagedTypes = staged.map((s) => s.type as string);
  const stagedReady = staged.length > 0 && requirementsMet(stagedTypes, requires);
  const missingTypes = requires.filter((r) => r.required && !stagedTypes.includes(r.type)).map((r) => DATA_TYPES[r.type].label);

  const handleUpload = async () => {
    setUploading(true);
    setUploadError(null);
    setUploadProgress({ done: 0, total: staged.length });
    try {
      const session = await createSession({
        name: datasetName.trim() || `Dataset ${new Date().toLocaleString()}`,
        data_format: pipeline === "generic" ? "tsv" : pipeline,
      });
      const uploaded: { name: string; type: string }[] = [];
      for (let i = 0; i < staged.length; i++) {
        setUploadProgress({ done: i, total: staged.length });
        // .biom/.shared keep their backend-native types
        const lower = staged[i].file.name.toLowerCase();
        let fileType: string = staged[i].type;
        if (lower.endsWith(".biom")) fileType = "biom";
        if (lower.endsWith(".shared")) fileType = "shared";
        await uploadFile(session.id, staged[i].file, fileType);
        uploaded.push({ name: staged[i].file.name, type: fileType });
      }
      setUploadProgress({ done: staged.length, total: staged.length });
      setStaged([]);
      setMySessions(null);  // the new dataset must appear under My Data
      setStoreSessionId(session.id);
      setSource("current");
      onSessionReady(session.id, uploaded);
    } catch (err) {
      setUploadError(`Upload failed: ${errorText(err)}`);
    } finally {
      setUploading(false);
      setUploadProgress(null);
    }
  };

  // ── demo tab state ──────────────────────────────────────────────────────
  const [demoLoading, setDemoLoading] = useState<string | null>(null);
  const [demoProgress, setDemoProgress] = useState<{ done: number; total: number; current: string } | null>(null);

  const handleDemo = async (dataset: DemoDataset) => {
    setUploadError(null);
    setDemoLoading(dataset.id);
    setDemoProgress({ done: 0, total: dataset.files.length, current: "" });
    try {
      const sid = await loadDemoDataset(dataset, (done, total, currentFile) =>
        setDemoProgress({ done, total, current: currentFile })
      );
      setMySessions(null);
      setStoreSessionId(sid);
      setSource("current");
      onSessionReady(sid, dataset.files.map((f) => ({ name: f.name, type: f.fileType })));
    } catch (err) {
      setUploadError(`Example data failed to load: ${errorText(err)}`);
    } finally {
      setDemoLoading(null);
      setDemoProgress(null);
    }
  };

  const currentTypes = (sessionFiles ?? []).map((f) => f.file_type);
  const currentReady = requirementsMet(currentTypes, requires);

  const body = (
    <Tabs value={source} onValueChange={(v) => setSource(v as typeof source)}>
      <TabsList className="grid w-full grid-cols-4">
        <TabsTrigger value="current" disabled={!sessionId}><FolderOpen className="mr-1 h-3.5 w-3.5" />Current Session</TabsTrigger>
        <TabsTrigger value="upload"><UploadCloud className="mr-1 h-3.5 w-3.5" />Upload Now</TabsTrigger>
        <TabsTrigger value="demo"><FlaskConical className="mr-1 h-3.5 w-3.5" />Example Data</TabsTrigger>
        <TabsTrigger value="mine" disabled={!token}><Database className="mr-1 h-3.5 w-3.5" />My Data</TabsTrigger>
      </TabsList>

      {/* ── my data: previously uploaded datasets (sessions) ── */}
      <TabsContent value="mine" className="mt-3 space-y-3">
        {!token ? (
          <p className="text-sm text-muted-foreground">Sign in to reuse your uploaded data.</p>
        ) : mineLoading ? (
          <div className="flex items-center gap-2 text-sm text-muted-foreground"><Loader2 className="h-4 w-4 animate-spin" />Loading datasets…</div>
        ) : (mySessions ?? []).length === 0 ? (
          <p className="text-sm text-muted-foreground">No uploaded datasets yet — create one from Upload Now or Example Data.</p>
        ) : (
          <>
            {mineError && <p className="text-sm text-destructive">{mineError}</p>}
            <ul className="space-y-1.5">
              {(mySessions ?? []).map((s) => (
                <li key={s.id} className="flex items-center gap-2 rounded-md border px-3 py-1.5 text-sm">
                  {renamingId === s.id ? (
                    <Input
                      autoFocus
                      value={renameValue}
                      onChange={(e) => setRenameValue(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") handleRename(s.id);
                        if (e.key === "Escape") setRenamingId(null);
                      }}
                      onBlur={() => handleRename(s.id)}
                      className="h-7 flex-1"
                    />
                  ) : (
                    <>
                      <button
                        className="flex-1 truncate text-left hover:text-primary"
                        title="Use this dataset"
                        onClick={() => handleSelectMine(s.id)}
                      >
                        {s.name}
                        <span className="ml-2 text-xs text-muted-foreground">
                          {s.file_count} files · {new Date(s.created_at).toLocaleString()}
                        </span>
                      </button>
                      {sessionId === s.id && <Badge className="border-0 bg-teal-100 text-teal-800">Current</Badge>}
                      <button
                        title="Rename"
                        className="text-muted-foreground hover:text-primary"
                        onClick={() => { setRenamingId(s.id); setRenameValue(s.name); }}
                      >
                        <Pencil className="h-3.5 w-3.5" />
                      </button>
                      <button title="Delete" className="text-muted-foreground hover:text-destructive" onClick={() => handleDelete(s.id)}>
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </>
                  )}
                </li>
              ))}
            </ul>
            <p className="text-xs text-muted-foreground">Click a dataset's name to reuse it in this module — no re-upload, no extra quota.</p>
          </>
        )}
      </TabsContent>

      {/* ── current session ── */}
      <TabsContent value="current" className="mt-3 space-y-3">
        {filesLoading ? (
          <div className="flex items-center gap-2 text-sm text-muted-foreground"><Loader2 className="h-4 w-4 animate-spin" />Loading session files…</div>
        ) : (sessionFiles ?? []).length === 0 ? (
          <p className="text-sm text-muted-foreground">This session has no files yet — switch to Upload Now or Example Data.</p>
        ) : (
          <>
            <ul className="space-y-1.5">
              {(sessionFiles ?? []).map((f) => {
                const t = (f.file_type in DATA_TYPES ? f.file_type : "microbiome") as DataType;
                return (
                  <li key={f.file_id} className="flex items-center gap-2 rounded-md border px-3 py-1.5 text-sm">
                    <Badge className={cn("border-0", TYPE_BADGE[t] ?? "bg-slate-200")}>{DATA_TYPES[t]?.label ?? f.file_type}</Badge>
                    <span className="flex-1 truncate">{f.original_name}</span>
                    {f.row_count != null && <span className="text-xs text-muted-foreground">{f.row_count} rows</span>}
                  </li>
                );
              })}
            </ul>
            <div className="flex items-center gap-3">
              <Button
                size="sm"
                disabled={!currentReady}
                onClick={() => sessionId && onSessionReady(sessionId, (sessionFiles ?? []).map((f) => ({ name: f.original_name, type: f.file_type })))}
              >
                Use Current Data
              </Button>
              {!currentReady && (
                <p className="text-xs text-amber-700">
                  Missing: {requires.filter((r) => r.required && !typeSatisfied(currentTypes, r.type as DataType)).map((r) => DATA_TYPES[r.type].label).join(", ")}
                </p>
              )}
            </div>
          </>
        )}
      </TabsContent>

      {/* ── upload now: two-level selection ── */}
      <TabsContent value="upload" className="mt-3 space-y-4">
        <div>
          <p className="mb-2 text-sm font-medium">① What kind of data is this? (sets the type label — no filename guessing)</p>
          <div className="flex flex-wrap gap-3">
            {(Object.keys(DATA_TYPES) as DataType[]).map((t) => (
              <label key={t} className="flex items-start gap-1.5 rounded-md border px-2.5 py-1.5 text-sm">
                <Checkbox
                  checked={selectedTypes.includes(t)}
                  onCheckedChange={(checked) =>
                    setSelectedTypes((prev) => (checked ? [...new Set([...prev, t])] : prev.filter((x) => x !== t)))
                  }
                />
                <span>
                  {DATA_TYPES[t].label}
                  <span className="block text-xs text-muted-foreground">{DATA_TYPES[t].hint}</span>
                </span>
              </label>
            ))}
          </div>
        </div>

        {selectedTypes.includes("microbiome") && (
          <div className="flex flex-wrap items-center gap-2">
            <p className="text-sm font-medium">② Which pipeline is the microbiome table from?</p>
            <Select value={pipeline} onValueChange={setPipeline}>
              <SelectTrigger className="w-44"><SelectValue /></SelectTrigger>
              <SelectContent>
                {MICROBIOME_PIPELINES.map((p) => (
                  <SelectItem key={p.id} value={p.id}>{p.label}</SelectItem>
                ))}
              </SelectContent>
            </Select>
            {PIPELINE_EXAMPLES[pipeline] && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={loadingExamples}
                onClick={stagePipelineExamples}
              >
                {loadingExamples && <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" />}
                Load example files for this pipeline
              </Button>
            )}
          </div>
        )}

        <div
          {...getRootProps()}
          className={cn(
            "flex cursor-pointer flex-col items-center justify-center gap-1 rounded-lg border-2 border-dashed p-6 text-center",
            isDragActive ? "border-primary bg-primary/5" : "border-border"
          )}
        >
          <input {...getInputProps()} />
          <UploadCloud className="h-6 w-6 text-muted-foreground" />
          <p className="text-sm">Drop files here, or click to select</p>
          <div className="mt-2 flex items-center gap-2" onClick={(e) => e.stopPropagation()}>
            <span className="text-xs text-muted-foreground">Dataset name</span>
            <Input
              value={datasetName}
              onChange={(e) => setDatasetName(e.target.value)}
              placeholder={`Dataset ${new Date().toLocaleString()}`}
              className="h-7 w-64"
            />
          </div>
          <p className="text-xs text-muted-foreground">
            Accepting: {selectedTypes.map((t) => DATA_TYPES[t].label).join(" + ")}
          </p>
        </div>

        {staged.length > 0 && (
          <ul className="space-y-1.5">
            {staged.map((s) => (
              <li key={s.id} className="flex items-center gap-2 rounded-md border px-3 py-1.5 text-sm">
                <Select
                  value={s.type}
                  onValueChange={(v) => setStaged((prev) => prev.map((x) => (x.id === s.id ? { ...x, type: v as DataType } : x)))}
                >
                  <SelectTrigger className="h-7 w-36 border-0 shadow-none">
                    <Badge className={cn("border-0", TYPE_BADGE[s.type])}>{DATA_TYPES[s.type].label}</Badge>
                  </SelectTrigger>
                  <SelectContent>
                    {(Object.keys(DATA_TYPES) as DataType[]).map((t) => (
                      <SelectItem key={t} value={t}>{DATA_TYPES[t].label}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <span className="flex-1 truncate">{s.file.name}</span>
                <span className="text-xs text-muted-foreground">{(s.file.size / 1024).toFixed(0)} KB</span>
                <button onClick={() => setStaged((prev) => prev.filter((x) => x.id !== s.id))} className="text-muted-foreground hover:text-destructive">
                  <X className="h-3.5 w-3.5" />
                </button>
              </li>
            ))}
          </ul>
        )}

        {uploadError && <p className="text-sm text-destructive">{uploadError}</p>}
        {uploadProgress && (
          <div className="space-y-1">
            <Progress value={(uploadProgress.done / Math.max(uploadProgress.total, 1)) * 100} />
            <p className="text-xs text-muted-foreground">Uploading {uploadProgress.done}/{uploadProgress.total}…</p>
          </div>
        )}

        <div className="flex items-center gap-3">
          <Button size="sm" disabled={!stagedReady || uploading} onClick={handleUpload}>
            {uploading && <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" />}
            Upload & Use
          </Button>
          {staged.length > 0 && !stagedReady && missingTypes.length > 0 && (
            <p className="text-xs text-amber-700">Still needed: {missingTypes.join(", ")}</p>
          )}
        </div>
      </TabsContent>

      {/* ── example data ── */}
      <TabsContent value="demo" className="mt-3 space-y-3">
        {/* A failure here is set on the same state the Upload Now panel shows;
            it has to be visible on this panel too (guests hit it at once). */}
        {uploadError && (
          <p role="alert" className="text-sm text-destructive">{uploadError}</p>
        )}
        <div className="grid gap-2 sm:grid-cols-2">
          {DEMO_DATASETS.map((d) => (
            <button
              key={d.id}
              onClick={() => handleDemo(d)}
              disabled={demoLoading !== null}
              className={cn(
                "rounded-lg border p-3 text-left transition-colors hover:border-primary/50",
                demoLoading === d.id && "border-primary"
              )}
            >
              <p className="text-sm font-medium">{d.label}</p>
              <p className="mt-0.5 text-xs text-muted-foreground">{d.description}</p>
              <p className="mt-1 text-xs text-muted-foreground">{d.files.length} files · one click</p>
              {demoLoading === d.id && demoProgress && (
                <div className="mt-2 space-y-1">
                  <Progress value={(demoProgress.done / Math.max(demoProgress.total, 1)) * 100} />
                  <p className="text-xs text-muted-foreground">Loading {demoProgress.done}/{demoProgress.total}…</p>
                </div>
              )}
            </button>
          ))}
        </div>
      </TabsContent>
    </Tabs>
  );

  if (variant === "inline") return body;

  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-base">Data Source</CardTitle>
      </CardHeader>
      <CardContent>{body}</CardContent>
    </Card>
  );
}

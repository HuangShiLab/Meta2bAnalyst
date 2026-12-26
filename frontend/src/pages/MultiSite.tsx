import { useState, useRef, useCallback, useEffect } from "react";
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/card";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Select, SelectTrigger, SelectValue, SelectContent, SelectItem } from "@/components/ui/select";
import { Slider } from "@/components/ui/slider";
import { Label } from "@/components/ui/label";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { PlotlyChart } from "@/components/shared/PlotlyChart";
import { useSessionStore } from "@/stores/sessionStore";
import { useRequiredSession } from "@/hooks/useRequiredSession";
import { useMetadataColumns } from "@/hooks/useMetadataColumns";
import { NoSessionBanner } from "@/components/shared/NoSessionBanner";
import { DataSourceSelector } from "@/components/data/DataSourceSelector";
import { StatusAlert } from "@/components/shared/StatusAlert";
import { EngineNotice } from "@/components/shared/EngineNotice";
import { useAnalysis, inAlertOnly } from "@/hooks/useAnalysis";
import { downloadFigure, downloadCSV, downloadPDF } from "@/utils/api";
import type { PlotlyFigure, AnalysisJobResponse } from "@/types";
import {
  Globe,
  MapPin,
  Clock,
  GitMerge,
  BarChart3,
  Play,
  Image as ImageIcon,
  FileSpreadsheet,
  Loader2,
  HelpCircle,
  FileText,
  Upload,
  Database,
  Users,
} from "lucide-react";
import { cn } from "@/lib/utils";

/** Select value for "this session has no such column". */
const NO_COLUMN = "__none__";
const SITE_LIKE = /site|position|location|cohort|body|plaque|tissue|sample.?type|region/i;
const SUBJECT_LIKE = /subject|participant|patient|individual|host|person|donor/i;
const TIME_LIKE = /visit|time|day|week|month|date|period/i;

function ParameterItem({ label, children, tooltip }: { label: string; children: React.ReactNode; tooltip?: string }) {
  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2">
        <Label className="text-sm font-medium">{label}</Label>
        {tooltip && (
          <div className="relative group">
            <HelpCircle className="h-3.5 w-3.5 text-muted-foreground cursor-help" />
            <div className="absolute bottom-full left-1/2 -translate-x-1/2 mb-1 hidden group-hover:block w-48 p-2 bg-popover text-xs rounded shadow border z-50">
              {tooltip}
            </div>
          </div>
        )}
      </div>
      {children}
    </div>
  );
}

function ResultSection({
  title,
  plotData,
  tableData,
  stats,
  isLoading,
  onRun,
  runLabel = "Run Analysis",
  runDisabled = false,
  runHint,
}: {
  title: string;
  plotData?: PlotlyFigure;
  tableData?: Record<string, string | number>[];
  stats?: Record<string, unknown>;
  isLoading: boolean;
  onRun: () => void;
  runLabel?: string;
  /** The analysis cannot run with the current mapping (e.g. no time column). */
  runDisabled?: boolean;
  runHint?: string;
}) {
  const resultRef = useRef<HTMLDivElement>(null);

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div className="space-y-1">
          <Button
            onClick={onRun}
            disabled={isLoading || runDisabled}
            title={runHint}
            data-testid="multi-site-run"
            className="gap-2"
          >
            {isLoading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
            {isLoading ? "Running..." : runLabel}
          </Button>
          {runDisabled && runHint && (
            <p className="text-xs text-muted-foreground max-w-xs">{runHint}</p>
          )}
        </div>
        {isLoading && <Progress value={65} className="w-40 h-2" />}
      </div>
      {!isLoading && <EngineNotice stats={stats} />}

      {isLoading && (
        <div className="flex items-center justify-center h-64 rounded-lg border border-border bg-muted/50">
          <div className="flex flex-col items-center gap-2">
            <Loader2 className="h-8 w-8 animate-spin text-primary" />
            <p className="text-sm text-muted-foreground">Analysis in progress...</p>
          </div>
        </div>
      )}

      <div ref={resultRef} className="space-y-4">
        {plotData && !isLoading && (
          <Card>
            <CardHeader className="pb-2">
              <div className="flex items-center justify-between">
                <CardTitle className="text-lg">{title}</CardTitle>
                <div className="flex gap-2">
                  <Button variant="outline" size="sm" className="gap-1" onClick={() => downloadFigure(plotData, 'png')}>
                    <ImageIcon className="h-3.5 w-3.5" /> PNG
                  </Button>
                  <Button variant="outline" size="sm" className="gap-1" onClick={() => downloadFigure(plotData, 'svg')}>
                    <ImageIcon className="h-3.5 w-3.5" /> SVG
                  </Button>
                  {tableData && (
                    <Button variant="outline" size="sm" className="gap-1" onClick={() => downloadCSV(tableData, 'data.csv')}>
                      <FileSpreadsheet className="h-3.5 w-3.5" /> CSV
                    </Button>
                  )}
                  <Button variant="outline" size="sm" className="gap-1" onClick={() => downloadPDF(plotData, tableData || [], 'analysis_result.pdf')}>
                    <FileText className="h-3.5 w-3.5" /> PDF
                  </Button>
                </div>
              </div>
            </CardHeader>
            <CardContent>
              <div className="h-[400px] w-full">
                <PlotlyChart figure={plotData} className="h-full" />
              </div>
            </CardContent>
          </Card>
        )}

        {stats && !isLoading && (
          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-lg">Statistics</CardTitle>
            </CardHeader>
            <CardContent>
              <div className="grid grid-cols-3 gap-4">
                {Object.entries(stats).map(([key, value]) => (
                  <div key={key} className="rounded-lg bg-muted/50 p-3">
                    <p className="text-xs text-muted-foreground uppercase">{key.replace(/_/g, ' ')}</p>
                    <p className="text-lg font-semibold mt-1">
                      {typeof value === 'number' ? value.toFixed(4) : String(value)}
                    </p>
                  </div>
                ))}
              </div>
            </CardContent>
          </Card>
        )}

        {tableData && !isLoading && tableData.length > 0 && (
          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-lg">Data Table</CardTitle>
            </CardHeader>
            <CardContent>
              <div className="overflow-auto max-h-64">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b">
                      {Object.keys(tableData[0]).map((col) => (
                        <th key={col} className="text-left px-3 py-2 font-medium text-muted-foreground">{col}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {tableData.slice(0, 20).map((row, i) => (
                      <tr key={i} className="border-b last:border-0 hover:bg-muted/50">
                        {Object.values(row).map((val, j) => (
                          <td key={j} className="px-3 py-2 font-mono text-xs">{String(val)}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
                {tableData.length > 20 && (
                  <p className="text-xs text-muted-foreground mt-2 text-center">Showing 20 of {tableData.length} rows</p>
                )}
              </div>
            </CardContent>
          </Card>
        )}
      </div>
    </div>
  );
}

export function MultiSite() {
  const sessionStore = useSessionStore();
  const setCurrentStep = useSessionStore((state) => state.setCurrentStep);
  const { runAnalysis, isLoading, result, clearResult, clearCache, error: analysisError } = useAnalysis();

  useEffect(() => {
    setCurrentStep("multi-site");
  }, [setCurrentStep]);

  // Data mapping state
  // "" = the metadata has no such column: it is left out of the request
  // instead of being replaced by the first metadata column (which sent
  // "Group" as both subject and time on the saliva/urine demo)
  const [siteColumn, setSiteColumn] = useState("");
  const [subjectColumn, setSubjectColumn] = useState("");
  const [timeColumn, setTimeColumn] = useState("");
  const [referenceSite, setReferenceSite] = useState("");

  // Tab 1: Cross-Site Comparison state
  const [comparisonType, setComparisonType] = useState<"pcoa" | "permanova" | "pairwise">("pcoa");
  const [comparisonDistance, setComparisonDistance] = useState("Bray-Curtis");
  const [comparisonShapeBy, setComparisonShapeBy] = useState("Site");

  // Tab 2: Site-Specific Markers state
  const [markerPvalue, setMarkerPvalue] = useState(0.05);

  // Tab 3: Temporal/Progression Analysis state
  const [temporalType, setTemporalType] = useState<"trajectory" | "anova" | "trend">("trajectory");
  const [temporalDistance, setTemporalDistance] = useState("Bray-Curtis");

  // Tab 4: Cross-Site Network state
  const [networkThreshold, setNetworkThreshold] = useState(0.3);

  const { sessionId, hasSession } = useRequiredSession();
  // Grouping variables come from the uploaded metadata, not a fixed list.
  const { groupingColumns, levelsOf } = useMetadataColumns(sessionId);
  const metadataColumns = groupingColumns.map((c) => c.name);
  /** The sites present in the selected site column (reference-site choices). */
  const siteLevels = levelsOf(siteColumn);
  // The column was not named like a body site and got selected by its level
  // count (below). On a single-site session with clinical metadata that is the
  // disease status: say so next to the selector instead of letting the page
  // compare "sites" called Healthy and Non-healthy.
  const siteColumnGuessed = Boolean(siteColumn) && !SITE_LIKE.test(siteColumn);

  // Snap the column defaults to columns that actually exist in the uploaded
  // metadata. The hard-coded defaults ("Site"/"Subject"/"Visit") 400 with a
  // bare KeyError on datasets that name these differently (e.g. the saliva/
  // urine demo, where site lives in "Position").
  useEffect(() => {
    if (metadataColumns.length === 0) return;
    const pickSite = (current: string): string => {
      if (metadataColumns.includes(current)) return current;
      const hit = metadataColumns.find((c) => SITE_LIKE.test(c));
      if (hit) return hit;
      // no site-named column: the categorical column with the fewest levels
      // that is neither a subject nor a time variable
      const rest = groupingColumns.filter(
        (c) => !SUBJECT_LIKE.test(c.name) && !TIME_LIKE.test(c.name),
      );
      return [...rest].sort((a, b) => a.n_levels - b.n_levels)[0]?.name ?? metadataColumns[0];
    };
    // an optional mapping stays empty when nothing plausible exists
    const pickOptional = (current: string, preferred: RegExp): string =>
      metadataColumns.includes(current)
        ? current
        : (metadataColumns.find((c) => preferred.test(c)) ?? "");
    const nextSite = pickSite(siteColumn);
    setSiteColumn(nextSite);
    setSubjectColumn((v) => pickOptional(v, SUBJECT_LIKE));
    setTimeColumn((v) => pickOptional(v, TIME_LIKE));
    // shape-by: another grouping variable when the metadata has one, else the site
    const shapeCandidates = groupingColumns.filter(
      (c) => c.name !== nextSite && !SUBJECT_LIKE.test(c.name) && c.n_levels <= 12,
    );
    setComparisonShapeBy((v) =>
      metadataColumns.includes(v) && v !== nextSite
        ? v
        : ([...shapeCandidates].sort((a, b) => a.n_levels - b.n_levels)[0]?.name ?? nextSite));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [metadataColumns.join(",")]);

  // The reference site must be one of the sites in the data (the fixed list
  // Oral/Gut/Skin/... made marker discovery report "0 significant" on every
  // other dataset: an unknown reference matches no sample).
  useEffect(() => {
    if (siteLevels.length === 0) return;
    setReferenceSite((v) => (siteLevels.includes(v) ? v : siteLevels[0]));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [siteLevels.join("|")]);

  const handleRunComparison = useCallback(async () => {
    clearResult();
    let response: AnalysisJobResponse;

    if (comparisonType === "pcoa") {
      response = await runAnalysis("multisite-pcoa", sessionId, {
        distance_metric: comparisonDistance === "Bray-Curtis" ? "braycurtis" : comparisonDistance.toLowerCase(),
        site_column: siteColumn,
        group_column: comparisonShapeBy,
        subject_column: subjectColumn || undefined,
        connect_subjects: false,
      });
    } else if (comparisonType === "permanova") {
      response = await runAnalysis("multisite-permanova", sessionId, {
        distance_metric: comparisonDistance === "Bray-Curtis" ? "braycurtis" : comparisonDistance.toLowerCase(),
        site_column: siteColumn,
        group_column: comparisonShapeBy,
        permutations: 999,
      });
    } else {
      // pairwise beta-diversity - use pcoa for visualization
      response = await runAnalysis("multisite-pcoa", sessionId, {
        distance_metric: comparisonDistance === "Bray-Curtis" ? "braycurtis" : comparisonDistance.toLowerCase(),
        site_column: siteColumn,
        group_column: comparisonShapeBy,
        subject_column: subjectColumn || undefined,
        connect_subjects: false,
      });
    }

    sessionStore.addAnalysisHistoryItem({
      id: response.job_id,
      type: "Cross-Site Comparison",
      label: `${comparisonType} (${comparisonDistance})`,
      timestamp: new Date().toISOString(),
      status: "success",
      plotData: response.plot_data,
      statistics: response.statistics,
      tableData: response.data,
      params: {
        comparisonType,
        distanceMethod: comparisonDistance,
        siteColumn,
        shapeBy: comparisonShapeBy,
      },
    });
  }, [comparisonType, comparisonDistance, comparisonShapeBy, siteColumn, subjectColumn, runAnalysis, sessionId, clearResult, sessionStore]);

  const handleRunMarkers = useCallback(async () => {
    clearResult();
    const response = await runAnalysis("multisite-markers", sessionId, {
      site_column: siteColumn,
      reference_site: referenceSite,
      subject_column: subjectColumn || undefined,
      pvalue_threshold: markerPvalue,
      fc_threshold: 1.5,
    });

    sessionStore.addAnalysisHistoryItem({
      id: response.job_id,
      type: "Site-Specific Markers",
      label: "Wilcoxon vs reference site",
      timestamp: new Date().toISOString(),
      status: "success",
      plotData: response.plot_data,
      statistics: response.statistics,
      tableData: response.data,
      params: {
        siteColumn,
        referenceSite,
        pValueThreshold: markerPvalue,
      },
    });
  }, [siteColumn, subjectColumn, referenceSite, markerPvalue, runAnalysis, sessionId, clearResult, sessionStore]);

  const handleRunTemporal = useCallback(async () => {
    clearResult();
    let response: AnalysisJobResponse;

    if (temporalType === "trajectory") {
      response = await runAnalysis("multisite-temporal", sessionId, {
        distance_metric: temporalDistance === "Bray-Curtis" ? "braycurtis" : temporalDistance.toLowerCase(),
        subject_column: subjectColumn || undefined,
        time_column: timeColumn || undefined,
        site_column: siteColumn,
      });
    } else if (temporalType === "anova") {
      response = await runAnalysis("multisite-permanova", sessionId, {
        distance_metric: temporalDistance === "Bray-Curtis" ? "braycurtis" : temporalDistance.toLowerCase(),
        site_column: siteColumn,
        group_column: timeColumn,
        permutations: 999,
      });
    } else {
      response = await runAnalysis("multisite-temporal", sessionId, {
        distance_metric: temporalDistance === "Bray-Curtis" ? "braycurtis" : temporalDistance.toLowerCase(),
        subject_column: subjectColumn || undefined,
        time_column: timeColumn || undefined,
        site_column: siteColumn,
      });
    }

    sessionStore.addAnalysisHistoryItem({
      id: response.job_id,
      type: "Temporal Analysis",
      label: temporalType,
      timestamp: new Date().toISOString(),
      status: "success",
      plotData: response.plot_data,
      statistics: response.statistics,
      tableData: response.data,
      params: {
        temporalType,
        distanceMethod: temporalDistance,
        subjectColumn,
        timeColumn,
        siteColumn,
      },
    });
  }, [temporalType, temporalDistance, subjectColumn, timeColumn, siteColumn, runAnalysis, sessionId, clearResult, sessionStore]);

  const handleRunNetwork = useCallback(async () => {
    clearResult();
    const response = await runAnalysis("multisite-network-compare", sessionId, {
      site_column: siteColumn,
      threshold: networkThreshold,
    });

    sessionStore.addAnalysisHistoryItem({
      id: response.job_id,
      type: "Cross-Site Network",
      label: "Spearman network comparison",
      timestamp: new Date().toISOString(),
      status: "success",
      plotData: response.plot_data,
      statistics: response.statistics,
      tableData: response.data,
      params: {
        threshold: networkThreshold,
        siteColumn,
      },
    });
  }, [networkThreshold, siteColumn, runAnalysis, sessionId, clearResult, sessionStore]);

  return (
    <div data-testid="multi-site-page" className={cn("space-y-6")}>
      {!hasSession && <NoSessionBanner />}
      {analysisError && <StatusAlert status="error" title="Analysis failed" description={analysisError} />}
      <div>
        <DataSourceSelector
          requires={[
            { type: "microbiome", label: "Microbiome abundance table (per site)", required: true, formats: [".csv", ".tsv", ".txt"] },
            { type: "metadata", label: "Grouping metadata (per site)", required: true, formats: [".csv", ".tsv", ".txt"] },
          ]}
          sessionId={hasSession ? sessionId : null}
          onSessionReady={(sid) => {
            // A newly confirmed data source (another dataset, or new files in this
            // one) must not reuse results cached for what was there before.
            clearCache();
            sessionStore.setSessionId(sid);
          }}
        />

        <h1 data-testid="multi-site-title" className="text-2xl font-bold tracking-tight flex items-center gap-2">
          <Globe className="h-6 w-6" /> Multi-Site Integration
        </h1>
        <p className="text-muted-foreground">
          Analyze microbiome data across multiple study sites, body sites, time points, or disease cohorts
        </p>
      </div>

      {/* Data Configuration Card */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Database className="h-5 w-5" /> Data Configuration
          </CardTitle>
          <CardDescription>
            Map your metadata columns for multi-site analysis. Upload either multiple tables (one per site) or a single merged table with a Site column.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
            <ParameterItem label="Site Column" tooltip="Column identifying site/cohort/body site">
              <Select value={siteColumn} onValueChange={setSiteColumn}>
                <SelectTrigger>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {metadataColumns.map((col) => (
                    <SelectItem key={col} value={col}>{col}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </ParameterItem>
            {siteColumnGuessed && (
              <p role="note" data-testid="site-column-guessed" className="md:col-span-2 lg:col-span-3 text-xs text-amber-700">
                No metadata column is named like a body site; &ldquo;{siteColumn}&rdquo; was selected because it has the
                fewest levels. Confirm that it tells the body sites apart -- a disease status, a sex or a
                treatment arm is not a site -- or choose the right column.
              </p>
            )}

            <ParameterItem label="Subject Column" tooltip="Column identifying individual subjects (needed for paired comparisons)">
              <Select
                value={subjectColumn || NO_COLUMN}
                onValueChange={(v) => setSubjectColumn(v === NO_COLUMN ? "" : v)}
              >
                <SelectTrigger data-testid="select-subject-column"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value={NO_COLUMN}>(none — samples are treated as unpaired)</SelectItem>
                  {metadataColumns.map((col) => (
                    <SelectItem key={col} value={col}>{col}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </ParameterItem>

            <ParameterItem label="Time/Visit Column" tooltip="Column for longitudinal timepoints (optional)">
              <Select
                value={timeColumn || NO_COLUMN}
                onValueChange={(v) => setTimeColumn(v === NO_COLUMN ? "" : v)}
              >
                <SelectTrigger data-testid="select-time-column"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value={NO_COLUMN}>(none — cross-sectional data)</SelectItem>
                  {metadataColumns.map((col) => (
                    <SelectItem key={col} value={col}>{col}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </ParameterItem>

            <ParameterItem label="Reference Site" tooltip="Reference site for differential comparisons">
              <Select value={referenceSite} onValueChange={setReferenceSite}>
                <SelectTrigger><SelectValue placeholder="Pick the site column first" /></SelectTrigger>
                <SelectContent>
                  {siteLevels.map((site) => (
                    <SelectItem key={site} value={site}>{site}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </ParameterItem>
          </div>

          {/* Upload Area */}
          <div className="mt-6 p-6 border-2 border-dashed border-border rounded-lg bg-muted/30">
            <div className="flex flex-col items-center gap-3 text-center">
              <Upload className="h-8 w-8 text-muted-foreground" />
              <div>
                <p className="text-sm font-medium">Upload Multi-Site Data</p>
                <p className="text-xs text-muted-foreground mt-1">
                  Upload multiple microbiome tables (one per site) or a single merged table with a Site column
                </p>
              </div>
              <div className="flex gap-2">
                <Button variant="outline" size="sm" className="gap-1">
                  <Database className="h-3.5 w-3.5" /> Upload Tables
                </Button>
                <Button variant="outline" size="sm" className="gap-1">
                  <Users className="h-3.5 w-3.5" /> Upload Metadata
                </Button>
              </div>
            </div>
          </div>
        </CardContent>
      </Card>

      <Tabs defaultValue="comparison" className="w-full">
        <TabsList className="grid grid-cols-4 w-full">
          <TabsTrigger data-testid="tab-comparison" value="comparison" className="gap-2">
            <MapPin className="h-4 w-4" /> Cross-Site Comparison
          </TabsTrigger>
          <TabsTrigger data-testid="tab-markers" value="markers" className="gap-2">
            <BarChart3 className="h-4 w-4" /> Site-Specific Markers
          </TabsTrigger>
          <TabsTrigger data-testid="tab-temporal" value="temporal" className="gap-2">
            <Clock className="h-4 w-4" /> Temporal / Progression
          </TabsTrigger>
          <TabsTrigger data-testid="tab-network" value="network" className="gap-2">
            <GitMerge className="h-4 w-4" /> Cross-Site Network
          </TabsTrigger>
        </TabsList>

        {/* Tab 1: Cross-Site Comparison */}
        <TabsContent value="comparison" className="space-y-4 mt-4">
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
            <div className="lg:col-span-1 space-y-4">
              <Card>
                <CardHeader>
                  <CardTitle>Comparison Parameters</CardTitle>
                  <CardDescription>Configure cross-site comparison</CardDescription>
                </CardHeader>
                <CardContent className="space-y-6">
                  <ParameterItem label="Analysis Type">
                    <RadioGroup
                      value={comparisonType}
                      onValueChange={(v) => setComparisonType(v as "pcoa" | "permanova" | "pairwise")}
                      className="grid grid-cols-1 gap-2"
                    >
                      <div className="flex items-center space-x-2">
                        <RadioGroupItem value="pcoa" id="pcoa" />
                        <Label htmlFor="pcoa" className="cursor-pointer">Multi-Site PCoA</Label>
                      </div>
                      <div className="flex items-center space-x-2">
                        <RadioGroupItem value="permanova" id="permanova" />
                        <Label htmlFor="permanova" className="cursor-pointer">PERMANOVA (Site Effect)</Label>
                      </div>
                      <div className="flex items-center space-x-2">
                        <RadioGroupItem value="pairwise" id="pairwise" />
                        <Label htmlFor="pairwise" className="cursor-pointer">Pairwise Beta-Diversity</Label>
                      </div>
                    </RadioGroup>
                  </ParameterItem>

                  <ParameterItem label="Distance Algorithm">
                    <Select value={comparisonDistance} onValueChange={setComparisonDistance}>
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="Bray-Curtis">Bray-Curtis</SelectItem>
                        <SelectItem value="Jaccard">Jaccard</SelectItem>
                        <SelectItem value="Euclidean">Euclidean</SelectItem>
                        <SelectItem value="Aitchison">Aitchison</SelectItem>
                      </SelectContent>
                    </Select>
                  </ParameterItem>

                  <ParameterItem label="Shape By" tooltip="Additional grouping for point shapes">
                    <Select value={comparisonShapeBy} onValueChange={setComparisonShapeBy}>
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {metadataColumns.map((col) => (
                          <SelectItem key={col} value={col}>{col}</SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </ParameterItem>
                </CardContent>
              </Card>
            </div>

            <div className="lg:col-span-2">
              <ResultSection
                title={
                  comparisonType === "pcoa"
                    ? "Multi-Site PCoA"
                    : comparisonType === "permanova"
                    ? "PERMANOVA Results"
                    : "Pairwise Beta-Diversity"
                }
                plotData={result?.plot_data}
                tableData={result?.data}
                stats={result?.statistics}
                isLoading={isLoading}
                onRun={inAlertOnly(handleRunComparison)}
              />
            </div>
          </div>
        </TabsContent>

        {/* Tab 2: Site-Specific Markers */}
        <TabsContent value="markers" className="space-y-4 mt-4">
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
            <div className="lg:col-span-1 space-y-4">
              <Card>
                <CardHeader>
                  <CardTitle>Marker Discovery Parameters</CardTitle>
                  <CardDescription>Configure site-specific biomarker analysis</CardDescription>
                </CardHeader>
                <CardContent className="space-y-6">
                  <p className="text-xs text-muted-foreground">
                    Each site is compared with the reference site on CLR-transformed abundances
                    (Wilcoxon rank-sum; paired Wilcoxon when the same subjects appear at both sites),
                    with Benjamini-Hochberg correction.
                  </p>
                  <ParameterItem label="Reference Site">
                    <Select value={referenceSite} onValueChange={setReferenceSite}>
                      <SelectTrigger><SelectValue placeholder="Pick the site column first" /></SelectTrigger>
                      <SelectContent>
                        {siteLevels.map((site) => (
                          <SelectItem key={site} value={site}>{site}</SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </ParameterItem>

                  <ParameterItem label={`P-value Threshold (${markerPvalue.toFixed(3)})`}>
                    <Slider
                      value={[markerPvalue]}
                      onValueChange={(v) => setMarkerPvalue(v[0])}
                      min={0.001}
                      max={0.1}
                      step={0.001}
                    />
                  </ParameterItem>

                </CardContent>
              </Card>
            </div>

            <div className="lg:col-span-2">
              <ResultSection
                title="Site-Specific Markers"
                plotData={result?.plot_data}
                tableData={result?.data}
                stats={result?.statistics}
                isLoading={isLoading}
                onRun={inAlertOnly(handleRunMarkers)}
              />
            </div>
          </div>
        </TabsContent>

        {/* Tab 3: Temporal/Progression Analysis */}
        <TabsContent value="temporal" className="space-y-4 mt-4">
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
            <div className="lg:col-span-1 space-y-4">
              <Card>
                <CardHeader>
                  <CardTitle>Temporal Analysis Parameters</CardTitle>
                  <CardDescription>Configure longitudinal or progression analysis</CardDescription>
                </CardHeader>
                <CardContent className="space-y-6">
                  <ParameterItem label="Analysis Type">
                    <RadioGroup
                      value={temporalType}
                      onValueChange={(v) => setTemporalType(v as "trajectory" | "anova" | "trend")}
                      className="grid grid-cols-1 gap-2"
                    >
                      <div className="flex items-center space-x-2">
                        <RadioGroupItem value="trajectory" id="trajectory" />
                        <Label htmlFor="trajectory" className="cursor-pointer">Longitudinal Trajectory</Label>
                      </div>
                      <div className="flex items-center space-x-2">
                        <RadioGroupItem value="anova" id="anova" />
                        <Label htmlFor="anova" className="cursor-pointer">Repeated Measures ANOVA</Label>
                      </div>
                      <div className="flex items-center space-x-2">
                        <RadioGroupItem value="trend" id="trend" />
                        <Label htmlFor="trend" className="cursor-pointer">Trend Analysis</Label>
                      </div>
                    </RadioGroup>
                  </ParameterItem>

                  {temporalType === "trajectory" && (
                    <ParameterItem label="Distance Algorithm">
                      <Select value={temporalDistance} onValueChange={setTemporalDistance}>
                        <SelectTrigger>
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="Bray-Curtis">Bray-Curtis</SelectItem>
                          <SelectItem value="Jaccard">Jaccard</SelectItem>
                          <SelectItem value="Euclidean">Euclidean</SelectItem>
                          <SelectItem value="Aitchison">Aitchison</SelectItem>
                        </SelectContent>
                      </Select>
                    </ParameterItem>
                  )}

                  <ParameterItem label="Subject Column">
                    <Select
                      value={subjectColumn || NO_COLUMN}
                      onValueChange={(v) => setSubjectColumn(v === NO_COLUMN ? "" : v)}
                    >
                      <SelectTrigger><SelectValue /></SelectTrigger>
                      <SelectContent>
                        <SelectItem value={NO_COLUMN}>(none — samples are treated as unpaired)</SelectItem>
                        {metadataColumns.map((col) => (
                          <SelectItem key={col} value={col}>{col}</SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </ParameterItem>

                  <ParameterItem label="Time/Visit Column">
                    <Select
                      value={timeColumn || NO_COLUMN}
                      onValueChange={(v) => setTimeColumn(v === NO_COLUMN ? "" : v)}
                    >
                      <SelectTrigger><SelectValue /></SelectTrigger>
                      <SelectContent>
                        <SelectItem value={NO_COLUMN}>(none — cross-sectional data)</SelectItem>
                        {metadataColumns.map((col) => (
                          <SelectItem key={col} value={col}>{col}</SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </ParameterItem>
                </CardContent>
              </Card>
            </div>

            <div className="lg:col-span-2">
              <ResultSection
                title={
                  temporalType === "trajectory"
                    ? "Longitudinal Trajectory"
                    : temporalType === "anova"
                    ? "Repeated Measures ANOVA"
                    : "Trend Analysis"
                }
                plotData={result?.plot_data}
                tableData={result?.data}
                stats={result?.statistics}
                isLoading={isLoading}
                onRun={inAlertOnly(handleRunTemporal)}
                runDisabled={!timeColumn}
                runHint={
                  !timeColumn
                    ? "The metadata has no time/visit column, so there is no trajectory to follow (pick one under Time/Visit Column if it is named differently)."
                    : undefined
                }
              />
            </div>
          </div>
        </TabsContent>

        {/* Tab 4: Cross-Site Network */}
        <TabsContent value="network" className="space-y-4 mt-4">
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
            <div className="lg:col-span-1 space-y-4">
              <Card>
                <CardHeader>
                  <CardTitle>Network Parameters</CardTitle>
                  <CardDescription>Configure cross-site network analysis</CardDescription>
                </CardHeader>
                <CardContent className="space-y-6">
                  <p className="text-xs text-muted-foreground">
                    A Spearman correlation network is built per site above the threshold; the result
                    lists shared and site-specific edges and the hub taxa of each site.
                  </p>
                  <ParameterItem label={`Correlation Threshold (${networkThreshold.toFixed(2)})`}>
                    <Slider
                      value={[networkThreshold]}
                      onValueChange={(v) => setNetworkThreshold(v[0])}
                      min={0.1}
                      max={0.5}
                      step={0.05}
                    />
                  </ParameterItem>
                </CardContent>
              </Card>
            </div>

            <div className="lg:col-span-2">
              <ResultSection
                title="Cross-Site Network Comparison"
                plotData={result?.plot_data}
                tableData={result?.data}
                stats={result?.statistics}
                isLoading={isLoading}
                onRun={inAlertOnly(handleRunNetwork)}
              />
            </div>
          </div>
        </TabsContent>
      </Tabs>
    </div>
  );
}

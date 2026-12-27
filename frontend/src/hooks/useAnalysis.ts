import { useCallback, useState } from "react";
import { NO_SESSION_MESSAGE } from "@/hooks/useRequiredSession";
import type {
  AnalysisJobResponse,
  PlotlyFigure,
  AlphaDiversityParams,
  BetaDiversityParams,
  DifferentialParams,
  HeatmapParams,
  NetworkParams,
  MLParams,
  StrainCompositionParams,
  StrainDiversityParams,
  StrainDifferentialParams,
  StrainNetworkParams,
  MultiOmicsParams,
} from "@/types";
import {
  runAlphaDiversity,
  runBetaDiversity,
  runPCoA,
  runNMDS,
  runDifferential,
  runPERMANOVA,
  runANOSIM,
  runRandomForest,
  runHeatmap,
  runStackedBar,
  runVolcano,
  runRarefaction,
  runTaxonomyBar,
  runCoreMicrobiome,
  runMOFA,
  runALDEx2,
  runSongbird,
  runEnterotype,
  runWGCNA,
  runDIABLO,
  runNetworkAnalysis,
  runHierarchicalClustering,
  runSourceTracking,
  runFunctionalPrediction,
  runPathwayAnalysis,
  runAdvancedDimred,
  runStrainComposition,
  runStrainAlpha,
  runStrainBeta,
  runStrainDifferential,
  runStrainDominance,
  runStrainReplacement,
  runMultiOmicsAnalysis,
  runMetabolomicsAnalysis,
  runSparseCCA,
  runRDA,
  runO2PLS,
  runMultiSitePCoA,
  runMultiSitePERMANOVA,
  runMultiSiteMarkers,
  runMultiSiteTemporal,
  runMultiSiteNetworkCompare,
} from "@/utils/api";
import api from "@/utils/api";

export type AnalysisType =
  | 'alpha-diversity'
  | 'beta-diversity'
  | 'pcoa'
  | 'nmds'
  | 'differential'
  | 'permanova'
  | 'anosim'
  | 'random-forest'
  | 'heatmap'
  | 'stacked-bar'
  | 'volcano'
  | 'strain-composition'
  | 'strain-alpha'
  | 'strain-beta'
  | 'strain-differential'
  | 'strain-dominance'
  | 'strain-replacement'
  | 'network'
  | 'cross-omics'
  | 'metabolomics'
  | 'sparse-cca'
  | 'rda'
  | 'o2pls'
  | 'multisite-pcoa'
  | 'multisite-permanova'
  | 'multisite-markers'
  | 'multisite-temporal'
  | 'multisite-network-compare'
  | 'rarefaction'
  | 'taxonomy-bar'
  | 'core-microbiome'
  | 'mofa'
  | 'aldex2'
  | 'songbird'
  | 'enterotype'
  | 'wgcna'
  | 'diablo'
  | 'hierarchical-clustering'
  | 'source-tracking'
  | 'functional-prediction'
  | 'pathway'
  | 'advanced-dimred';

interface AnalysisState {
  isLoading: boolean;
  error: string | null;
  result: AnalysisJobResponse | null;
}

const initialState: AnalysisState = {
  isLoading: false,
  error: null,
  result: null,
};

/** Axios failures carry the backend's explanation in response.data.detail —
 * surface it instead of the generic "Request failed with status code 400". */
const errorMessage = (err: unknown): string => {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof detail === "string" && detail) return detail;
  return err instanceof Error ? err.message : "Analysis failed";
};

/**
 * Wrap an analysis click handler. runAnalysis rethrows after it has put the
 * backend's explanation into the error state, and nothing above the page
 * handlers catches -- so a refused analysis ("KEGG pathways need a KO-indexed
 * table") surfaced as an unhandled promise rejection on every page but
 * Multi-omics. The alert is the message; the rejection is console noise.
 */
export const inAlertOnly =
  (fn: () => Promise<unknown>) =>
  () => {
    fn().catch(() => undefined);
  };

export function useAnalysis() {
  const [state, setState] = useState<AnalysisState>(initialState);
  const [resultsCache, setResultsCache] = useState<Record<string, AnalysisJobResponse>>({});

  const runAnalysis = useCallback(
    async (
      type: AnalysisType,
      sessionId: string,
      params:
        | AlphaDiversityParams
        | BetaDiversityParams
        | DifferentialParams
        | HeatmapParams
        | NetworkParams
        | MLParams
        | StrainCompositionParams
        | StrainDiversityParams
        | StrainDifferentialParams
        | StrainNetworkParams
        | MultiOmicsParams
        | Record<string, unknown>
    ) => {
      // Single choke point: an absent session must fail with an explanation
      // rather than requesting /sessions//analyze/... or a placeholder id.
      if (!sessionId) {
        setState({ isLoading: false, error: NO_SESSION_MESSAGE, result: null });
        throw new Error(NO_SESSION_MESSAGE);
      }

      setState((prev) => ({ ...prev, isLoading: true, error: null }));

      // The session is part of the key: the analysis pages let the user switch
      // datasets without leaving (My Data / Example Data), and a key made of
      // the analysis and its parameters alone served the previous dataset's
      // numbers under the new one's name.
      const cacheKey = `${sessionId}|${type}-${JSON.stringify(params)}`;
      if (resultsCache[cacheKey]) {
        setState({ isLoading: false, error: null, result: resultsCache[cacheKey] });
        return resultsCache[cacheKey];
      }

      try {
        let response: AnalysisJobResponse;

        switch (type) {
          case 'alpha-diversity':
            response = await runAlphaDiversity(sessionId, params as AlphaDiversityParams);
            break;
          case 'beta-diversity':
            response = await runBetaDiversity(sessionId, params as BetaDiversityParams);
            break;
          case 'pcoa':
            response = await runPCoA(sessionId, params as BetaDiversityParams);
            break;
          case 'nmds':
            response = await runNMDS(sessionId, params as BetaDiversityParams);
            break;
          case 'differential':
            response = await runDifferential(sessionId, params as DifferentialParams);
            break;
          case 'permanova':
            response = await runPERMANOVA(sessionId, params as BetaDiversityParams);
            break;
          case 'anosim':
            response = await runANOSIM(sessionId, params as BetaDiversityParams);
            break;
          case 'random-forest':
            response = await runRandomForest(sessionId, params as MLParams);
            break;
          case 'heatmap':
            response = await runHeatmap(sessionId, params as HeatmapParams);
            break;
          case 'stacked-bar':
            response = await runStackedBar(sessionId, params as Record<string, unknown>);
            break;
          case 'volcano':
            response = await runVolcano(sessionId, params as DifferentialParams);
            break;
          case 'strain-composition':
            response = await runStrainComposition(sessionId, params as StrainCompositionParams);
            break;
          case 'strain-alpha':
            response = await runStrainAlpha(sessionId, params as StrainDiversityParams);
            break;
          case 'strain-beta':
            response = await runStrainBeta(sessionId, params as StrainDiversityParams);
            break;
          case 'strain-differential':
            response = await runStrainDifferential(sessionId, params as StrainDifferentialParams);
            break;
          case 'strain-dominance':
            response = await runStrainDominance(sessionId, params as Record<string, unknown>);
            break;
          case 'strain-replacement':
            response = await runStrainReplacement(sessionId, params as Record<string, unknown>);
            break;
          case 'network':
            response = await runNetworkAnalysis(sessionId, params as Record<string, unknown>);
            break;
          case 'hierarchical-clustering':
            response = await runHierarchicalClustering(sessionId, params as Record<string, unknown>);
            break;
          case 'source-tracking':
            response = await runSourceTracking(sessionId, params as Record<string, unknown>);
            break;
          case 'functional-prediction':
            response = await runFunctionalPrediction(sessionId, params as Record<string, unknown>);
            break;
          case 'pathway':
            response = await runPathwayAnalysis(sessionId, params as Record<string, unknown>);
            break;
          case 'advanced-dimred':
            response = await runAdvancedDimred(sessionId, params as Record<string, unknown>);
            break;
          case 'cross-omics':
            response = await runMultiOmicsAnalysis(sessionId, params as MultiOmicsParams);
            break;
          case 'metabolomics':
            response = await runMetabolomicsAnalysis(sessionId, params as MultiOmicsParams);
            break;
          case 'sparse-cca':
            response = await runSparseCCA(sessionId, params as MultiOmicsParams);
            break;
          case 'rda':
            response = await runRDA(sessionId, params as MultiOmicsParams);
            break;
          case 'o2pls':
            response = await runO2PLS(sessionId, params as MultiOmicsParams);
            break;
          case 'multisite-pcoa':
            response = await runMultiSitePCoA(sessionId, params as Record<string, unknown>);
            break;
          case 'multisite-permanova':
            response = await runMultiSitePERMANOVA(sessionId, params as Record<string, unknown>);
            break;
          case 'multisite-markers':
            response = await runMultiSiteMarkers(sessionId, params as Record<string, unknown>);
            break;
          case 'multisite-temporal':
            response = await runMultiSiteTemporal(sessionId, params as Record<string, unknown>);
            break;
          case 'multisite-network-compare':
            response = await runMultiSiteNetworkCompare(sessionId, params as Record<string, unknown>);
            break;
          case 'rarefaction':
            response = await runRarefaction(sessionId, params as Record<string, unknown>);
            break;
          case 'taxonomy-bar':
            response = await runTaxonomyBar(sessionId, params as Record<string, unknown>);
            break;
          case 'core-microbiome':
            response = await runCoreMicrobiome(sessionId, params as Record<string, unknown>);
            break;
          case 'mofa':
            response = await runMOFA(sessionId, params as Record<string, unknown>);
            break;
          case 'aldex2':
            response = await runALDEx2(sessionId, params as Record<string, unknown>);
            break;
          case 'songbird':
            response = await runSongbird(sessionId, params as Record<string, unknown>);
            break;
          case 'enterotype':
            response = await runEnterotype(sessionId, params as Record<string, unknown>);
            break;
          case 'wgcna':
            response = await runWGCNA(sessionId, params as Record<string, unknown>);
            break;
          case 'diablo':
            response = await runDIABLO(sessionId, params as Record<string, unknown>);
            break;
          default:
            throw new Error(`Unknown analysis type: ${type}`);
        }

        // Queued (Celery) endpoints return {status:'pending', job_id} — poll
        // until the worker finishes, then load the stored result. Synchronous
        // endpoints return the payload directly. Both are normalized into the
        // flat AnalysisJobResponse shape the result sections render; without
        // this, queued analyses silently rendered nothing.
        let payload = response as unknown as RawJobPayload;
        if (payload?.status === "pending" || payload?.status === "running") {
          if (payload.job_id === undefined || payload.job_id === null) {
            throw new Error("Analysis was queued but no job id was returned");
          }
          payload = await waitForJobResult(sessionId, payload.job_id);
        }
        const normalized = normalizeJobPayload(payload);
        const normalizedHasContent = Boolean(
          normalized.plot_data || normalized.statistics || normalized.data
        );

        setResultsCache((prev) => ({ ...prev, ...(normalizedHasContent ? { [cacheKey]: normalized } : {}) }));
        setState({ isLoading: false, error: null, result: normalized });
        return normalized;
      } catch (err) {
        const message = errorMessage(err);
        setState({ isLoading: false, error: message, result: null });
        throw err;
      }
    },
    [resultsCache]
  );

  const clearResult = useCallback(() => {
    setState(initialState);
  }, []);

  const clearCache = useCallback(() => {
    setResultsCache({});
  }, []);

  return {
    runAnalysis,
    clearResult,
    clearCache,
    isLoading: state.isLoading,
    error: state.error,
    result: state.result,
    resultsCache,
  };
}

// ─────────────────────────────── Section Analysis (multi-section state)

// ─────────────────────────────── Section analysis (MultiOmics & friends)

const JOB_POLL_INTERVAL_MS = 2000;
const JOB_POLL_TIMEOUT_MS = 5 * 60 * 1000;

/** Raw shape returned by POST /analyze/* (AnalysisResponse) and GET /jobs/{id}/result. */
interface RawJobPayload {
  job_id?: number | string;
  status?: string;
  result_data?: Record<string, unknown>;
  plot_data?: unknown;
  message?: string;
  detail?: string;
  [key: string]: unknown;
}

const isPlotlyFigure = (v: unknown): v is PlotlyFigure => {
  if (!v || typeof v !== "object") return false;
  const fig = v as PlotlyFigure;
  return Array.isArray(fig.data) && typeof fig.layout === "object" && fig.layout !== null;
};

/** Depth-limited search for a Plotly-shaped dict ({data, layout}). */
const findFigureDeep = (obj: Record<string, unknown>, depth: number): PlotlyFigure | undefined => {
  for (const v of Object.values(obj)) {
    if (isPlotlyFigure(v)) return v;
    if (depth > 0 && v && typeof v === "object" && !Array.isArray(v)) {
      const found = findFigureDeep(v as Record<string, unknown>, depth - 1);
      if (found) return found;
    }
  }
  return undefined;
};

/**
 * The backend nests every analysis payload under result_data, and the exact
 * layout varies by analysis type (pcoa: result_data.plot_data; cross-omics:
 * result_data.plot_data + result_data.statistics; metabolomics marker:
 * result_data.marker_discovery.volcano_plot; permanova: flat scalars).
 * Normalize all of them into the flat AnalysisJobResponse shape the section
 * cards render.
 */
/** Top-level result fields that say which implementation produced the numbers. */
const PROVENANCE_KEYS = [
  "engine",
  "provenance_engine",
  "is_approximation",
  "is_validated",
  "approximation_note",
  "reporting_guidance",
] as const;

const normalizeJobPayload = (payload: RawJobPayload): AnalysisJobResponse => {
  const rd = (payload.result_data ?? {}) as Record<string, unknown>;

  let plot: PlotlyFigure | undefined;
  if (isPlotlyFigure(payload.plot_data)) plot = payload.plot_data;
  else if (isPlotlyFigure(rd.plot_data)) plot = rd.plot_data;
  else plot = findFigureDeep(rd, 2);

  let statistics: Record<string, unknown> | undefined;
  if (rd.statistics && typeof rd.statistics === "object" && !Array.isArray(rd.statistics)) {
    statistics = { ...(rd.statistics as Record<string, unknown>) };
    // A result with a statistics block used to drop the provenance the server
    // puts next to it (engine, is_approximation, …), so the engine notice never
    // appeared for ALDEx2, WGCNA or DIABLO; only the pages whose statistics
    // happen to hold the labels showed them.
    for (const key of PROVENANCE_KEYS) {
      if (key in rd && !(key in statistics)) statistics[key] = rd[key];
    }
  } else {
    // PERMANOVA-style flat results: surface the scalar fields as the stats card.
    const scalars = Object.fromEntries(
      Object.entries(rd).filter(([, v]) => ["string", "number", "boolean"].includes(typeof v))
    );
    if (Object.keys(scalars).length > 0) statistics = scalars;
  }

  const data = Array.isArray(rd.data)
    ? (rd.data as Record<string, string | number>[])
    : undefined;

  // Alpha-diversity results carry a data-driven test recommendation (with
  // its own statistics) alongside the user-selected method's results.
  const recommendation = (
    rd.method_recommendation && typeof rd.method_recommendation === "object"
      ? rd.method_recommendation
      : undefined
  ) as AnalysisJobResponse["recommendation"];
  const recommendedTestResults = (
    rd.recommended_test_results && typeof rd.recommended_test_results === "object"
      ? rd.recommended_test_results
      : undefined
  ) as AnalysisJobResponse["recommended_test_results"];

  return {
    success: true,
    job_id: String(payload.job_id ?? ""),
    plot_data: plot,
    statistics,
    data,
    recommendation,
    recommended_test_results: recommendedTestResults,
  };
};

/** Poll a queued (Celery) job until it finishes, then fetch its stored result. */
const waitForJobResult = async (
  sessionId: string,
  jobId: number | string
): Promise<RawJobPayload> => {
  const deadline = Date.now() + JOB_POLL_TIMEOUT_MS;
  for (;;) {
    const statusResp = await api.get(`/sessions/${sessionId}/jobs/${jobId}/status`);
    const jobStatus: string | undefined = statusResp.data?.status;

    if (jobStatus === "success" || jobStatus === "completed") {
      const resultResp = await api.get(`/sessions/${sessionId}/jobs/${jobId}/result`);
      return resultResp.data as RawJobPayload;
    }
    if (jobStatus === "failed") {
      throw new Error(statusResp.data?.message || "Analysis job failed");
    }
    if (Date.now() > deadline) {
      throw new Error("Analysis is taking too long; please check Results page later.");
    }
    await new Promise((resolve) => setTimeout(resolve, JOB_POLL_INTERVAL_MS));
  }
};

export function useSectionAnalysis() {
  const [results, setResults] = useState<Record<string, AnalysisJobResponse>>({});
  const [loading, setLoading] = useState<Record<string, boolean>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});

  const run = useCallback(
    async (key: string, type: AnalysisType, sessionId: string, params: Record<string, unknown>) => {
      if (!sessionId) {
        setErrors((prev) => ({ ...prev, [key]: NO_SESSION_MESSAGE }));
        throw new Error(NO_SESSION_MESSAGE);
      }
      setLoading((prev) => ({ ...prev, [key]: true }));
      setErrors((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });

      try {
        // Synchronous endpoints (rda, sparse-cca, ...) can legitimately take
        // minutes on large datasets; the default 60s axios timeout reported
        // them as failures even though the backend completed the job.
        const response = await api.post<RawJobPayload>(
          `/sessions/${sessionId}/analyze/${type}`,
          params,
          { timeout: JOB_POLL_TIMEOUT_MS }
        );
        let payload = response.data;

        // Large datasets are queued to Celery: the POST returns
        // {status: 'pending', job_id} with no result yet. Poll until the
        // worker finishes, then load the stored result.
        if (payload?.status === "pending" || payload?.status === "running") {
          if (payload.job_id === undefined || payload.job_id === null) {
            throw new Error("Analysis was queued but no job id was returned");
          }
          payload = await waitForJobResult(sessionId, payload.job_id);
        }

        const normalized = normalizeJobPayload(payload);
        setResults((prev) => ({ ...prev, [key]: normalized }));
        return normalized;
      } catch (err) {
        const message = errorMessage(err);
        setErrors((prev) => ({ ...prev, [key]: message }));
        throw err;
      } finally {
        setLoading((prev) => ({ ...prev, [key]: false }));
      }
    },
    []
  );

  const clear = useCallback((key: string) => {
    setResults((prev) => {
      const next = { ...prev };
      delete next[key];
      return next;
    });
    setErrors((prev) => {
      const next = { ...prev };
      delete next[key];
      return next;
    });
  }, []);

  return { results, loading, errors, run, clear };
}

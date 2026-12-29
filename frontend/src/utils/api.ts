import axios from "axios";
import type {
  AlphaDiversityParams,
  BetaDiversityParams,
  DifferentialParams,
  HeatmapParams,
  MLParams,
  StrainCompositionParams,
  StrainDiversityParams,
  StrainDifferentialParams,
  AnalysisJobResponse,
  MultiOmicsParams,
  MultiSitePCoAParams,
  MultiSitePERMANOVAParams,
  MultiSiteMarkerParams,
  MultiSiteTemporalParams,
  MultiSiteNetworkParams,
} from "@/types";

export const api = axios.create({
  baseURL: "/api/v1",
  headers: {
    "Content-Type": "application/json",
  },
  // Synchronous analysis endpoints (songbird, RDA, ...) legitimately run for
  // minutes; 60s reported them as failed while the backend kept computing.
  // Matches JOB_POLL_TIMEOUT_MS in hooks/useAnalysis.ts.
  timeout: 5 * 60 * 1000,
});

api.interceptors.request.use(
  (config) => {
    const token = localStorage.getItem("token");
    if (token) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
  },
  (error) => {
    return Promise.reject(error);
  }
);

api.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error.response?.status === 401) {
      localStorage.removeItem("token");
      window.location.href = "/login";
    }
    return Promise.reject(error);
  }
);

export default api;

/**
 * Every session the caller can see. The list endpoint answers one page of a hundred at a time,
 * oldest first, and a caller that reads one page never sees a dataset created after the account's
 * first hundred (2026-12-29: the data source selector and the account page both did).
 */
export async function listAllSessions<T = unknown>(): Promise<T[]> {
  const PAGE = 100;
  const all: T[] = [];
  for (let skip = 0; ; skip += PAGE) {
    const r = await api.get("/sessions", { params: { skip, limit: PAGE } });
    const page = (r.data?.sessions ?? r.data ?? []) as T[];
    all.push(...(Array.isArray(page) ? page : []));
    const total = typeof r.data?.total === "number" ? r.data.total : all.length;
    if (page.length < PAGE || all.length >= total) return all;
  }
}

// For bare fetch() call sites (Agent SSE, demo loader, workflow builder):
// merges the Bearer token into a headers object the same way the axios
// request interceptor does.
export const authHeaders = (extra: Record<string, string> = {}): Record<string, string> => {
  const token = localStorage.getItem("token");
  return token ? { ...extra, Authorization: `Bearer ${token}` } : extra;
};

// Session & upload APIs
export const createSession = async (payload: {
  name: string;
  data_format?: string;
  analysis_level?: string;
  description?: string;
}) => {
  const response = await api.post("/sessions", payload);
  return response.data as { id: string };
};

export const uploadFile = async (
  sessionId: string,
  file: File,
  fileType: string
) => {
  const formData = new FormData();
  formData.append("file", file);
  formData.append("file_type", fileType);
  const response = await api.post(`/sessions/${sessionId}/upload`, formData, {
    headers: { "Content-Type": "multipart/form-data" },
  });
  return response.data;
};

// One shape for every analysis call: POST the params under
// /sessions/{id}/analyze/{path}, unwrap the job envelope, and leave a console
// trace naming the analysis before the error reaches the caller.
async function postAnalysis<P>(
  sessionId: string,
  path: string,
  label: string,
  params: P
): Promise<AnalysisJobResponse> {
  try {
    const response = await api.post<AnalysisJobResponse>(
      `/sessions/${sessionId}/analyze/${path}`,
      params
    );
    return response.data;
  } catch (error) {
    console.warn(`${label} API failed`, error);
    throw error;
  }
}

// Species analysis APIs
export const runAlphaDiversity = (
  sessionId: string,
  params: AlphaDiversityParams
) => postAnalysis(sessionId, "alpha-diversity", "Alpha diversity", params);

export const runBetaDiversity = (
  sessionId: string,
  params: BetaDiversityParams
) => postAnalysis(sessionId, "beta-diversity", "Beta diversity", params);

export const runPCoA = (
  sessionId: string,
  params: BetaDiversityParams
) => postAnalysis(sessionId, "pcoa", "PCoA", params);

export const runNMDS = (
  sessionId: string,
  params: BetaDiversityParams
) => postAnalysis(sessionId, "nmds", "NMDS", params);

export const runDifferential = (
  sessionId: string,
  params: DifferentialParams
) => postAnalysis(sessionId, "differential", "Differential", params);

export const runPERMANOVA = (
  sessionId: string,
  params: BetaDiversityParams
) => postAnalysis(sessionId, "permanova", "PERMANOVA", params);

export const runANOSIM = (
  sessionId: string,
  params: BetaDiversityParams
) => postAnalysis(sessionId, "anosim", "ANOSIM", params);

export const runRandomForest = (
  sessionId: string,
  params: MLParams
) => postAnalysis(sessionId, "random-forest", "Random forest", params);

export const runHeatmap = (
  sessionId: string,
  params: HeatmapParams
) => postAnalysis(sessionId, "heatmap", "Heatmap", params);

export const runStackedBar = (
  sessionId: string,
  params: Record<string, unknown>
) => postAnalysis(sessionId, "stacked-bar", "Stacked bar", params);

// No separate backend endpoint: the volcano plot is the differential
// analysis' plot_data, produced by /analyze/differential.
export const runVolcano = (
  sessionId: string,
  params: DifferentialParams
) => postAnalysis(sessionId, "differential", "Volcano", params);

// Strain analysis APIs

export const runRarefaction = (
  sessionId: string,
  params: Record<string, unknown>
) => postAnalysis(sessionId, "rarefaction", "Rarefaction", params);

export const runTaxonomyBar = (
  sessionId: string,
  params: Record<string, unknown>
) => postAnalysis(sessionId, "taxonomy-bar", "Taxonomy bar", params);

export const runCoreMicrobiome = (
  sessionId: string,
  params: Record<string, unknown>
) => postAnalysis(sessionId, "core-microbiome", "Core microbiome", params);


export const runMOFA = (
  sessionId: string,
  params: Record<string, unknown>
) => postAnalysis(sessionId, "mofa", "MOFA", params);

export const runALDEx2 = (
  sessionId: string,
  params: Record<string, unknown>
) => postAnalysis(sessionId, "aldex2", "ALDEx2", params);

export const runSongbird = (
  sessionId: string,
  params: Record<string, unknown>
) => postAnalysis(sessionId, "songbird", "Songbird", params);

export const runEnterotype = (
  sessionId: string,
  params: Record<string, unknown>
) => postAnalysis(sessionId, "enterotype", "Enterotype", params);

export const runWGCNA = (
  sessionId: string,
  params: Record<string, unknown>
) => postAnalysis(sessionId, "wgcna", "WGCNA", params);

export const runDIABLO = (
  sessionId: string,
  params: Record<string, unknown>
) => postAnalysis(sessionId, "diablo", "DIABLO", params);

export const runStrainComposition = (
  sessionId: string,
  params: StrainCompositionParams
) => postAnalysis(sessionId, "strain/composition", "Strain composition", params);

export const runStrainAlpha = (
  sessionId: string,
  params: StrainDiversityParams
) => postAnalysis(sessionId, "strain/alpha", "Strain alpha", params);

export const runStrainBeta = (
  sessionId: string,
  params: StrainDiversityParams
) => postAnalysis(sessionId, "strain/beta", "Strain beta", params);

export const runStrainDifferential = (
  sessionId: string,
  params: StrainDifferentialParams
) => postAnalysis(sessionId, "strain/differential", "Strain differential", params);

export const runStrainDominance = (
  sessionId: string,
  params: Record<string, unknown>
) => postAnalysis(sessionId, "strain/dominance", "Strain dominance", params);

export const runStrainReplacement = (
  sessionId: string,
  params: Record<string, unknown>
) => postAnalysis(sessionId, "strain/replacement", "Strain replacement", params);

// Figure and table export
// Real client-side implementations live in figureExport (plotly.js render +
// hand-rolled single-page PDF; see that module for why not server-side).
export { downloadFigure, downloadFigurePdf } from "./figureExport";

export const downloadCSV = (data: Record<string, string | number>[], filename = 'data.csv') => {
  if (!data || data.length === 0) return;
  const headers = Object.keys(data[0]);
  const csv = [
    headers.join(','),
    ...data.map(row => headers.map(h => String(row[h] ?? '')).join(',')),
  ].join('\n');
  
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
};

// Multi-omics APIs
export const runMultiOmicsAnalysis = (
  sessionId: string,
  params: MultiOmicsParams
) => postAnalysis(sessionId, "cross-omics", "Multi-omics", params);

export const runMetabolomicsAnalysis = (
  sessionId: string,
  params: MultiOmicsParams
) => postAnalysis(sessionId, "metabolomics", "Metabolomics", params);

export const runSparseCCA = (
  sessionId: string,
  params: MultiOmicsParams
) => postAnalysis(sessionId, "sparse-cca", "Sparse CCA", params);

export const runRDA = (
  sessionId: string,
  params: MultiOmicsParams
) => postAnalysis(sessionId, "rda", "RDA", params);

export const runO2PLS = (
  sessionId: string,
  params: MultiOmicsParams
) => postAnalysis(sessionId, "o2pls", "O2PLS", params);

// Multi-site APIs
export const runMultiSitePCoA = (
  sessionId: string,
  params: MultiSitePCoAParams
) => postAnalysis(sessionId, "multisite-pcoa", "Multi-site PCoA", params);

export const runMultiSitePERMANOVA = (
  sessionId: string,
  params: MultiSitePERMANOVAParams
) => postAnalysis(sessionId, "multisite-permanova", "Multi-site PERMANOVA", params);

export const runMultiSiteMarkers = (
  sessionId: string,
  params: MultiSiteMarkerParams
) => postAnalysis(sessionId, "multisite-markers", "Multi-site markers", params);

export const runMultiSiteTemporal = (
  sessionId: string,
  params: MultiSiteTemporalParams
) => postAnalysis(sessionId, "multisite-temporal", "Multi-site temporal", params);

export const runMultiSiteNetworkCompare = (
  sessionId: string,
  params: MultiSiteNetworkParams
) => postAnalysis(sessionId, "multisite-network-compare", "Multi-site network compare", params);

// Advanced analysis APIs wired to their dedicated backend endpoints.
// No mock fallbacks: failures must surface as errors, never fabricated data.

export const runNetworkAnalysis = (
  sessionId: string,
  params: Record<string, unknown>
) => postAnalysis(sessionId, "network", "Network", params);

export const runHierarchicalClustering = (
  sessionId: string,
  params: Record<string, unknown>
) => postAnalysis(sessionId, "hierarchical-clustering", "Hierarchical clustering", params);

export const runSourceTracking = (
  sessionId: string,
  params: Record<string, unknown>
) => postAnalysis(sessionId, "source-tracking", "Source tracking", params);

export const runFunctionalPrediction = (
  sessionId: string,
  params: Record<string, unknown>
) => postAnalysis(sessionId, "functional-prediction", "Functional prediction", params);

export const runPathwayAnalysis = (
  sessionId: string,
  params: Record<string, unknown>
) => postAnalysis(sessionId, "pathway", "Pathway", params);

export const runAdvancedDimred = (
  sessionId: string,
  params: Record<string, unknown>
) => postAnalysis(sessionId, "advanced-dimred", "Advanced dimred", params);

// Data preparation APIs (inspect / filter / normalize) — real backend calls.

export interface InspectionResponse {
  session_id: string;
  file_type: string;
  sample_count: number;
  feature_count: number;
  sample_names: string[];
  summary: {
    /** what the table's numbers are: sequencing counts, proportions (each
     * sample sums to about 1), or something else (metabolome intensities,
     * transformed values); absent from servers before 2026-12-25 */
    value_scale?: "counts" | "relative_abundance" | "other";
    total_reads: number;
    mean_reads_per_sample: number;
    median_reads_per_sample: number;
    min_reads_per_sample: number;
    max_reads_per_sample: number;
    sparsity: number;
    top_features?: Record<string, number>;
  };
  preview?: Record<string, unknown>[];
  library_sizes?: Record<string, number>;
  metadata?: {
    metadata_samples?: number;
    table_samples?: number;
    matched_samples?: number;
    match_ratio?: number;
    n_metadata_columns?: number;
    unmatched_table_samples?: string[];
    unmatched_metadata_samples?: string[];
    error?: string;
  } | null;
}

export const getInspection = async (sessionId: string): Promise<InspectionResponse> => {
  const response = await api.get<InspectionResponse>(`/sessions/${sessionId}/inspect`);
  return response.data;
};

export interface FilterApiRequest {
  min_samples?: number;
  min_abundance?: number;
  max_features?: number | null;
  variance_remove_ratio?: number;
  variance_based?: "iqr" | "sd" | "cv";
  abundance_method?: "prevalence" | "mean" | "median";
}

export interface FilterApiResponse {
  row_count_before: number;
  row_count_after: number;
  column_count_before: number;
  column_count_after: number;
  samples_removed: number;
  features_removed: number;
  status: string;
}

export const filterData = async (
  sessionId: string,
  params: FilterApiRequest
): Promise<FilterApiResponse> => {
  const response = await api.post<FilterApiResponse>(`/sessions/${sessionId}/filter`, params);
  return response.data;
};

export interface NormalizeApiRequest {
  method: "relative" | "tss" | "css" | "uq" | "rle" | "tmm" | "clr" | "rarefaction" | "none";
  target_depth?: number | null;
  log_transform?: boolean;
}

export interface NormalizeApiResponse {
  method: string;
  status: string;
  [key: string]: unknown;
}

export const normalizeDataApi = async (
  sessionId: string,
  params: NormalizeApiRequest
): Promise<NormalizeApiResponse> => {
  const response = await api.post<NormalizeApiResponse>(`/sessions/${sessionId}/normalize`, params);
  return response.data;
};

/**
 * FuturesQuant API Service
 *
 * Centralized API client for communicating with the FastAPI backend.
 * Uses fetch (no extra dependency) with the Vite proxy (/api -> localhost:8000).
 */

interface ApiResponse<T> {
  success: boolean;
  data?: T;
  error?: string;
  message?: string;
}

const BASE = ''; // Vite proxy handles /api -> backend

async function request<T>(
  path: string,
  options: RequestInit = {}
): Promise<ApiResponse<T>> {
  const res = await fetch(`${BASE}${path}`, {
    headers: { 'Content-Type': 'application/json', ...options.headers as any },
    ...options,
  });
  if (!res.ok) {
    const text = await res.text();
    let detail: unknown;
    try { detail = JSON.parse(text).detail; } catch { /* Non-JSON response */ }
    throw new Error(typeof detail === 'string' ? detail : 'API Error ' + res.status);
  }
  return res.json();
}


export type FuturesMode = 'prepare' | 'research' | 'simulation' | 'agent' | 'gm' | 'sync' | 'fundamentals' | 'akshare_fundamentals';

export interface SupervisorSettings {
  ready: boolean; environment: boolean; baseUrl?: string; model?: string;
  protocol?: 'chat' | 'responses' | 'agent'; message?: string;
}
export interface AgentBudget {
  max_calls: number; worker_max_tokens: number; supervisor_max_calls: number; supervisor_max_tokens: number;
}
export interface ResearchState {
  model: string; worker: string; direction: string; round?: number; evaluated?: number; candidates?: number;
  metric?: string; reused: number; accepted?: string; baseline_warning?: string;
  usage: Record<'supervisor' | 'worker', { tokens: number; max_tokens: number; calls: number; max_calls: number; estimated: number }>;
  decisions: Array<{ step: string; hypothesis?: string; mechanism?: string; control?: string; falsifier?: string;
    tasks?: string[]; action?: string; focus?: string; reason?: string; candidate?: string }>;
  shortlist?: Array<{ candidate: string; days: number; short_sample: boolean; quality: number;
    paired_ic_delta: number | null; baseline_score_corr: number | null; eligible: boolean }>;
}
export interface ResearchWindow {
  /** Read-only boundary in archived four-stage runs. */
  review_end?: string;
  horizon?: number;
  start_date: string;
  train_end: string;
  validation_end: string;
  test_end: string;
}

export interface MiningStep {
  key: string;
  label: string;
  status: 'pending' | 'active' | 'waiting' | 'done' | 'paused' | 'stopped' | 'failed' | 'cancelled';
  detail?: string;
}
export interface LiveTrial {
  candidate: string;
  round: number;
  branch: number;
  phase: string;
  name: string;
  status: string;
  reason?: string | null;
  expressions: string[];
  quality: number | null;
  rank_ic_days?: number | null;
  daily_rank_icir?: number | null;
  first_half_ic?: number | null;
  second_half_ic?: number | null;
  paired_ic_delta?: number | null;
  baseline_score_corr?: number | null;
  incremental_ic?: number | null;
  t_stat?: number | null;
  mt_adjusted_t_stat?: number | null;
  daily_turnover?: number | null;
  cost_adj_sharpe?: number | null;
  roll_day_return_share?: number | null;
  max_library_corr?: number | null;
  ic_decay?: Record<string, number | null> | null;
  hard_gates?: { passed: boolean; strict?: boolean; failed_reasons?: string[] } | null;
  eligible?: boolean | null;
  cache_hit?: boolean;
}
export interface LiveRequestItem {
  role: 'supervisor' | 'worker';
  step: string;
  tokens: number;
  estimated?: boolean;
  status: string;
}
export interface PendingInboxNotice {
  id: string;
  step: string;
  created_at?: string | null;
  error?: string | null;
}
export interface LiveProgress {
  percent: number;
  elapsed_seconds: number;
  current_round: number;
  total_rounds: number;
  expected_trials: number;
  attempted_trials: number;
  evaluated_trials: number;
  rejected_trials: number;
  best_trial?: LiveTrial | null;
  steps: MiningStep[];
  trials: LiveTrial[];
  requests: LiveRequestItem[];
  pending_inbox?: PendingInboxNotice | null;
}

export interface FuturesTask {
  supervision?: ResearchState;
  liveProgress?: LiveProgress;
  taskId: string;
  status: string;
  stage: string;
  config: { configPath: string; mode: FuturesMode; researchWindow?: ResearchWindow };
  result?: { config?: string };
  progress: { message: string; progress: number; phase?: string; timestamp?: string };
}

export interface FuturesProfile {
  tradingDays: string[];
  pilotRanges?: [string, string][];
  calendarError?: string;
  configSha256: string;
  supervisor?: SupervisorSettings;
  config: {
    start_date: string | null;
    train_end: string | null;
    validation_end: string | null;
    test_end: string | null;
    exchanges: string[];
    data_version: string;
    rules_version: string;
    label_horizon_days: number;
    formal?: { warmup_start: string };
    training: { validation_block_days: number; model: string };
    execution_session: string;
    portfolio: { strategy: string };
    agent: AgentBudget & { provider: string; model: string; direction: string; mode: 'single' | 'semi_auto';
      review_after_round: number; rounds: number; min_validation_days: number };
  };
  inputs: Record<string, boolean>;
}

export interface FuturesRunSummary {
  research_window?: ResearchWindow | null;
  formal_review?: { status: string; prior_use?: string[]; frozen_at?: string };
  can_replay?: boolean;
  can_resume?: boolean;
  run_id: string;
  stage: string;
  status: string;
  data_version: string;
}

export interface FuturesRun {
  manifest: FuturesRunSummary & { files?: Record<string, string>; error?: string;
    supervision?: ResearchState; progress?: { message: string } };
  liveProgress?: LiveProgress;
  equity: Array<Record<string, number | string | null> & { phase: string }>;
  reports: {
    config?: Partial<ResearchWindow>;
    simulation_report?: Record<string, Record<string, number | string>>;
    gm_report?: { indicator: Record<string, number>; fill_count: number; rejections: number;
      equity_verified?: boolean; order_audit?: { requested_lots: number; filled_lots: number; unmatched_groups: number };
      next_open_audit?: { matched: number; missing: number; different: number } };
    agent_report?: { selection: string; selection_metric: string; trials: { candidate: string; quality?: number }[] };
  };
  tables: Record<string, { total: number | null; rows: Array<Record<string, number | string | boolean | null>> }>;
}
export interface FactorEvaluationRecord {
  run_id: string;
  factor_id: string;
  factor_name: string;
  data_version?: string | null;
  train_end?: string | null;
  validation_end?: string | null;
  research_window?: ResearchWindow | null;
  horizon?: number | null;
  is_formal: boolean;
  formal_approved: boolean;
  finished_at?: string | null;
  mean_daily_rank_ic?: number | null;
  daily_rank_icir?: number | null;
  mean_daily_ic?: number | null;
  mean_instrument_ic?: number | null;
  rank_ic_days?: number | null;
  evaluated_samples?: number | null;
  first_half_ic?: number | null;
  second_half_ic?: number | null;
  paired_ic_delta?: number | null;
  baseline_score_corr?: number | null;
  short_sample?: boolean;
  candidate?: string;
}
export interface FactorGmRun {
  run_id: string;
  winner_run?: string;
  net_return: number | null;
  execution_verified: boolean;
  orders?: number;
  fills?: number;
  rejections?: number;
  finished_at?: string | null;
}
export interface FactorGmValidationRun {
  run_id: string;
  scope: 'single_factor' | 'candidate';
  candidate?: string | null;
  factor_name?: string | null;
  strategy_id?: string | null;
  strategy_name?: string | null;
  start?: string | null;
  end?: string | null;
  pnl_ratio: number | null;
  pnl_ratio_annual: number | null;
  sharpe_ratio: number | null;
  max_drawdown: number | null;
  order_count?: number | null;
  fill_count?: number | null;
  rebalance_every?: number | null;
  rebalance_days?: number | null;
  roll_events?: number | null;
  execution_verified: boolean;
  synced_at?: string | null;
}
export interface FactorCorrelation {
  canonical_id: string;
  name: string;
  corr: number;
  abs_corr: number;
  samples: number;
}
export interface FuturesFactor {
  factor_id: string;
  canonical_id: string;
  name: string;
  aliases?: string[];
  expression: string;
  evaluations: number;
  duplicate_count?: number;
  categories?: string[];
  fields?: string[];
  roll_risk?: { level: 'low' | 'medium' | 'high'; reason: string };
  status?: 'active' | 'archived';
  stage?: 'gm_verified' | 'gm_tested' | 'formal_frozen' | 'formal_candidate' | 'pilot' | 'archived';
  note?: string;
  is_formal?: boolean;
  formal_approved?: boolean;
  best?: FactorEvaluationRecord | null;
  records?: FactorEvaluationRecord[];
  gm_runs?: FactorGmRun[];
  gm_validation_runs?: FactorGmValidationRun[];
  max_corr?: number | null;
  max_abs_corr?: number | null;
  most_correlated_with?: string | null;
  most_correlated_id?: string | null;
  redundant?: boolean;
  correlations?: FactorCorrelation[];
}
export interface FactorLibrarySummary {
  total: number;
  raw_rows: number;
  merged_duplicates: number;
  formal: number;
  pilot: number;
  gm_tested?: number;
  gm_val_synced?: number;
  archived: number;
  high_roll_risk: number;
  redundant: number;
}
export interface FactorComboResult {
  configPath: string;
  expressions: Record<string, string>;
  factorCount: number;
  yamlSnippet: string;
}
export interface TokenStepStat {
  step: string;
  calls: number;
  total_tokens: number;
  avg_tokens: number;
  max_tokens: number;
  min_tokens: number;
}
export interface TokenModelStat {
  model: string;
  runs: number;
  calls: number;
  total_tokens: number;
}
export interface TokenRunRow {
  run_id: string;
  status: string;
  model: string;
  worker: string;
  direction: string;
  started_at?: string | null;
  finished_at?: string | null;
  resume_from?: string | null;
  superseded: boolean;
  reused: number;
  supervisor_calls: number;
  supervisor_tokens: number;
  supervisor_estimated: number;
  supervisor_max_calls: number;
  supervisor_max_tokens: number;
  worker_calls: number;
  worker_tokens: number;
  worker_max_tokens: number;
  steps: Array<{ step: string; tokens: number; estimated: boolean; status: string }>;
  step_tokens: Record<string, number>;
}
export interface SupervisorTokenStats {
  summary: {
    total_runs: number;
    completed_runs: number;
    raw_runs: number;
    superseded_runs: number;
    supervisor_total_tokens: number;
    supervisor_total_calls: number;
    supervisor_estimated_calls: number;
    supervisor_avg_tokens_per_run: number;
    supervisor_avg_tokens_per_call: number;
    worker_total_tokens: number;
    worker_total_calls: number;
    reused_calls: number;
    live_running_tokens: number;
  };
  by_step: TokenStepStat[];
  by_model: TokenModelStat[];
  runs: TokenRunRow[];
}

function futuresQuery(configPath: string) {
  return new URLSearchParams({ configPath }).toString();
}

export function fetchFuturesProfile(path: string) {
  return request<FuturesProfile>('/api/v1/futures/profile?' + futuresQuery(path));
}

export function fetchFuturesRuns(path: string, window?: string) {
  const query = new URLSearchParams({ configPath: path });
  if (window) query.set('window', window);
  return request<{ runs: FuturesRunSummary[] }>('/api/v1/futures/runs?' + query);
}

export function fetchFuturesRun(path: string, id: string) {
  return request<FuturesRun>('/api/v1/futures/runs/' + encodeURIComponent(id) + '?' + futuresQuery(path));
}

export function fetchFuturesFactors(path: string, includeArchived = true) {
  const query = new URLSearchParams({ configPath: path, includeArchived: String(includeArchived) });
  return request<{ factors: FuturesFactor[]; summary?: FactorLibrarySummary }>('/api/v1/futures/factors?' + query);
}

export function fetchFuturesTokens(path: string) {
  return request<SupervisorTokenStats>('/api/v1/futures/tokens?' + futuresQuery(path));
}

export function updateFactorStatus(configPath: string, canonicalId: string, status: 'active' | 'archived', note?: string) {
  return request<{ canonical_id: string; status: string; note: string }>(
    '/api/v1/futures/factors/' + encodeURIComponent(canonicalId),
    { method: 'PATCH', body: JSON.stringify({ configPath, status, ...(note !== undefined ? { note } : {}) }) },
  );
}

export function deleteFuturesFactor(configPath: string, canonicalId: string) {
  return request<{ canonical_id: string; deleted_rows: number }>(
    '/api/v1/futures/factors/' + encodeURIComponent(canonicalId) + '?' + futuresQuery(configPath),
    { method: 'DELETE' },
  );
}

export function createFactorCombo(configPath: string, canonicalIds: string[], label = '') {
  return request<FactorComboResult>('/api/v1/futures/factors/combo', {
    method: 'POST', body: JSON.stringify({ configPath, canonicalIds, label }),
  });
}

export function saveSupervisor(baseUrl: string, model: string, key: string, protocol: string) {
  return request<SupervisorSettings>('/api/v1/futures/supervisor', {
    method: 'PUT', body: JSON.stringify({ baseUrl, model, key, protocol }),
  });
}

export function saveSupervisorAgentModel(model: string) {
  return request<SupervisorSettings>('/api/v1/futures/supervisor/agent-model', {
    method: 'PUT', body: JSON.stringify({ model }),
  });
}

export interface WorkBuddyModelItem {
  id: string;
  raw_id: string;
  name: string;
  credits?: string;
  context_length?: number | null;
  description?: string;
  realm?: string;
}

export interface WorkBuddyProxyKeyState {
  connected: boolean;
  key_id?: number;
  key_name?: string;
  key_prefix?: string;
  enabled?: boolean;
  allowed_models: string[];
  realm?: string;
  reason?: string;
}

export interface WorkerModelsPayload {
  provider: string;
  currentModel: string;
  models: WorkBuddyModelItem[];
  proxyKey: WorkBuddyProxyKeyState;
  inSync: boolean;
}

export interface WorkerModelSaveResult {
  model: string;
  configSha256: string;
  proxySynced: boolean;
  proxyWarning?: string | null;
  proxyKey: WorkBuddyProxyKeyState;
}

export function fetchWorkerModels(configPath: string) {
  return request<WorkerModelsPayload>('/api/v1/futures/worker/models?' + futuresQuery(configPath));
}

export function saveWorkerModel(configPath: string, model: string, syncProxy = true) {
  return request<WorkerModelSaveResult>('/api/v1/futures/worker/model', {
    method: 'PUT',
    body: JSON.stringify({ configPath, model, syncProxy }),
  });
}

export function startFutures(configPath: string, mode: FuturesMode,
  options: { researchWindow?: ResearchWindow; profileSha256?: string; start?: string; end?: string; winnerRun?: string; direction?: string;
    sectors?: string[]; agentMode?: 'single' | 'semi_auto'; resumeFrom?: string; agentBudget?: AgentBudget } = {}) {
  return request<{ taskId: string; task: FuturesTask }>('/api/v1/futures/start', {
    method: 'POST', body: JSON.stringify({ configPath, mode, ...options }),
  });
}

export function fetchFuturesTasks() {
  return request<{ tasks: FuturesTask[] }>('/api/v1/futures/tasks');
}

export function fetchFuturesTask(id: string) {
  return request<{ task: FuturesTask }>('/api/v1/futures/tasks/' + encodeURIComponent(id));
}

export function cancelFutures(id: string) {
  return request<{ task: FuturesTask }>('/api/v1/futures/tasks/' + encodeURIComponent(id), { method: 'DELETE' });
}

export function futuresFileUrl(path: string, id: string, kind: string) {
  return '/api/v1/futures/runs/' + encodeURIComponent(id) + '/files/' + encodeURIComponent(kind) + '?' + futuresQuery(path);
}

export interface DataTableMeta {
  key: string;
  label: string;
  exists: boolean;
  path?: string | null;
  size_bytes: number;
  rows: number;
  columns: Array<{ name: string; type: string }>;
}

export interface DataInventory {
  snapshot_dir: string;
  total_size_bytes: number;
  snapshot: {
    first?: string;
    last?: string;
    trading_days?: number;
    products?: number;
    contracts?: number;
    daily_bars?: number;
    missing_daily_bars?: number;
    excluded_ohlc?: number;
    trading_rows?: number;
    exchanges?: string[];
  };
  tables: DataTableMeta[];
  exchanges: Array<{ exchange: string; products: number; contracts: number; product_list: string[] }>;
  sectors: Array<{ sector: string; products: number; contracts: number; product_list: string[] }>;
  field_groups: Array<{
    key: string;
    label: string;
    items: Array<{ name: string; unit: string; description: string; available: boolean; rows?: number }>;
  }>;
  fundamentals_ready: boolean;
  fundamentals_sources?: string[];
  fundamentals_updated_at?: string | null;
  config_details: {
    formal: boolean;
    warmup_start?: string | null;
    start_date?: string | null;
    train_end?: string | null;
    validation_end?: string | null;
    test_end?: string | null;
    decision_time: string;
    execution_session: string;
    label_horizon_days: number;
    label_vol_standardized: boolean;
    max_gross_leverage: number;
    max_margin_fraction: number;
    commission_ratio: number;
    slippage_ratio: number;
    training_model: string;
    validation_block_days: number;
    min_history_days: number;
    roll_before_days: number;
    roll_oi_ratio: number;
    baseline_expressions: Record<string, string>;
  };
}

export interface DataTablePreview {
  table: string;
  label: string;
  total_rows: number;
  filtered_rows: number;
  offset: number;
  limit: number;
  columns: string[];
  rows: Array<Record<string, string | number | boolean | null>>;
}

export function fetchDataInventory(configPath: string) {
  return request<DataInventory>('/api/v1/futures/data/inventory?' + futuresQuery(configPath));
}

export function fetchDataPreview(configPath: string, table: string, opts: { limit?: number; offset?: number; search?: string } = {}) {
  const params = new URLSearchParams({ configPath, table });
  if (opts.limit != null) params.set('limit', String(opts.limit));
  if (opts.offset != null) params.set('offset', String(opts.offset));
  if (opts.search) params.set('search', opts.search);
  return request<DataTablePreview>('/api/v1/futures/data/preview?' + params.toString());
}

export function syncFactorGmValidation(
  configPath: string,
  payload: { runId: string; candidate?: string | null; factorName?: string | null; expression?: string | null },
) {
  return request<FactorGmValidationRun>('/api/v1/futures/factors/gm-validation-sync', {
    method: 'POST',
    body: JSON.stringify({
      configPath,
      runId: payload.runId,
      candidate: payload.candidate || undefined,
      factorName: payload.factorName || undefined,
      expression: payload.expression || undefined,
    }),
  });
}

export interface FundamentalProviderInfo {
  name: string;
  label: string;
  description: string;
}

export interface FundamentalProvidersPayload {
  providers: FundamentalProviderInfo[];
  externalDir: string;
  externalFiles: string[];
}

export interface ExternalFundamentalsImportResult {
  path?: string | null;
  rows: number;
  added_rows?: number;
  fields?: string[];
  sources?: string[];
  products?: number;
  imported_files?: string[];
  outliers_removed?: number;
  duplicates_removed?: number;
  dropped_sparse_fields?: string[];
  unmapped_products?: string[];
}

export function fetchFundamentalProviders(configPath: string) {
  return request<FundamentalProvidersPayload>('/api/v1/futures/fundamentals/providers?' + futuresQuery(configPath));
}

export function fetchFundamentalTemplate() {
  return request<{ filename: string; csv: string }>('/api/v1/futures/fundamentals/template');
}

export function importExternalFundamentals(
  configPath: string,
  payload: {
    filePath?: string;
    filename?: string;
    contentBase64?: string;
    sourceName?: string;
    minDateCoverage?: number;
    ffillMaxDays?: number;
  } = {},
) {
  return request<ExternalFundamentalsImportResult>('/api/v1/futures/fundamentals/import', {
    method: 'POST',
    body: JSON.stringify({ configPath, ...payload }),
  });
}

// 统一 API 客户端：相对路径走 Vite proxy（dev）或同源静态托管（prod）
const BASE = ""
const API_KEY_STORAGE = "alphagen.apiKey"

export function getApiKey(): string {
  try { return sessionStorage.getItem(API_KEY_STORAGE) || "" } catch { return "" }
}

export function setApiKey(key: string): void {
  try {
    if (key) sessionStorage.setItem(API_KEY_STORAGE, key)
    else sessionStorage.removeItem(API_KEY_STORAGE)
  } catch { /* ignore */ }
}

function authHeaders(): Record<string, string> {
  const key = getApiKey()
  return key ? { "X-API-Key": key } : {}
}

export const DEFAULT_TIMEOUT_MS = 30000

function timeoutSignal(timeoutMs: number): AbortSignal | undefined {
  if (timeoutMs <= 0) return undefined
  const anyAbort = AbortSignal as any
  if (typeof anyAbort?.timeout === "function") return anyAbort.timeout(timeoutMs)
  return undefined
}

function isTimeoutError(e: any): boolean {
  return e?.name === "AbortError" || e?.name === "TimeoutError" || e?.code === 23
}

/** 统一带超时的 fetch：避免后端卡住时前端永久 loading、轮询无法恢复。 */
async function fetchWithTimeout(url: string, options: RequestInit, timeoutMs: number): Promise<Response> {
  if (options.signal) return fetch(url, options)
  const signal = timeoutSignal(timeoutMs)
  try {
    return await fetch(url, signal ? { ...options, signal } : options)
  } catch (e: any) {
    if (isTimeoutError(e)) {
      const err: any = new Error(`请求超时（${Math.round(timeoutMs / 1000)} 秒），请稍后重试`)
      err.status = 0
      err.timeout = true
      throw err
    }
    throw e
  }
}

/** 把 FastAPI 错误体解析为可读文案：支持字符串 detail、对象 report 与 422 校验错误数组。 */
function parseErrorPayload(d: any, fallback: string): { msg: string; report: any } {
  let msg = fallback
  let report: any = null
  if (!d || typeof d !== "object") return { msg, report }
  const detail = d.detail
  if (Array.isArray(detail)) {
    const parts = detail.map((it: any) => {
      if (!it || typeof it !== "object") return String(it)
      const loc = Array.isArray(it.loc) ? it.loc.filter((x: any) => x !== "body").join(".") : ""
      const text = typeof it.msg === "string" ? it.msg : JSON.stringify(it)
      return loc ? `${loc}: ${text}` : text
    }).filter(Boolean)
    if (parts.length) msg = parts.join("；")
  } else if (detail && typeof detail === "object") {
    msg = detail.detail || detail.message || fallback
    report = detail.report ?? d.report ?? null
  } else if (typeof detail === "string" && detail) {
    msg = detail
    report = d.report ?? null
  } else if (typeof d.error === "string" && d.error) {
    msg = d.error
    report = d.report ?? null
  }
  return { msg, report }
}

async function req<T = any>(path: string, options?: RequestInit, timeoutMs: number = DEFAULT_TIMEOUT_MS): Promise<T> {
  const res = await fetchWithTimeout(`${BASE}${path}`, {
    ...options,
    headers: { "Content-Type": "application/json", ...authHeaders(), ...(options?.headers || {}) },
  }, timeoutMs)
  if (!res.ok) {
    let msg = res.statusText
    let report: any = null
    try {
      const d = await res.json()
      const parsed = parseErrorPayload(d, msg)
      msg = parsed.msg
      report = parsed.report
    } catch {}
    if (res.status === 401 && msg === res.statusText) msg = "未授权：请在设置页填写 API Key"
    if (res.status === 401 && typeof msg === "string" && !msg.includes("API Key")) msg = `${msg}（请在设置页填写 API Key）`
    const err: any = new Error(typeof msg === "string" ? msg : res.statusText)
    err.report = report
    err.status = res.status
    throw err
  }
  try {
    return (await res.json()) as T
  } catch {
    // 反向代理错误页/服务异常时返回 HTML 等非 JSON 内容：给出可读错误而不是 SyntaxError
    const err: any = new Error(`响应解析失败（HTTP ${res.status}）：服务返回了非 JSON 内容`)
    err.status = res.status
    throw err
  }
}

export const api = {
  health: () => req("/api/health"),
  catalog: () => req("/api/catalog"),
  systemStatus: () => req("/api/system/status"),

  parse: (expression: string) =>
    req("/api/expression/parse", { method: "POST", body: JSON.stringify({ expression }) }),
  evaluate: (payload: { expression: string; data?: string; target_horizon?: number; train_end?: string; ic_period?: number; max_backtrack_days?: number }) =>
    req("/api/expression/evaluate", { method: "POST", body: JSON.stringify(payload) }, 60000),

  getConfig: () => req("/api/config"),
  setConfig: (config: Record<string, any>) =>
    req("/api/config", { method: "POST", body: JSON.stringify(config) }),
  resetConfig: () => req("/api/config/reset", { method: "POST" }),

  dataList: () => req("/api/data/list"),
  dataPreview: (name: string, rows = 30) =>
    req(`/api/data/preview?name=${encodeURIComponent(name)}&rows=${rows}`),
  generateData: (payload: Record<string, any>) =>
    req("/api/data/generate", { method: "POST", body: JSON.stringify(payload) }),
  // fuyao 所有参数（含 API Key）均由前端本次 POST 传入，后端不读环境变量、key 不进 URL
  fuyaoSearch: (
    q: string,
    api_key: string,
    opts: number | { limit?: number; exchange?: string; asset_type?: string } = 10,
  ) => {
    const o = typeof opts === "number" ? { limit: opts } : opts
    return req("/api/data/fuyao/search", {
      method: "POST",
      body: JSON.stringify({
        q, api_key,
        limit: o.limit ?? 10,
        ...(o.exchange ? { exchange: o.exchange } : {}),
        ...(o.asset_type ? { asset_type: o.asset_type } : {}),
      }),
    })
  },
  fuyaoFetch: (payload: Record<string, any>) =>
    req("/api/data/fuyao/fetch", { method: "POST", body: JSON.stringify(payload) }),
  uploadData: async (file: File) => {
    const fd = new FormData()
    fd.append("file", file)
    const res = await fetchWithTimeout(
      `${BASE}/api/data/upload`,
      { method: "POST", body: fd, headers: authHeaders() },
      120000,
    )
    if (!res.ok) {
      let msg = "上传失败", report: any = null
      try {
        const d = await res.json()
        const parsed = parseErrorPayload(d, msg)
        msg = parsed.msg
        report = parsed.report
      } catch {}
      const err: any = new Error(msg); err.report = report; err.status = res.status
      throw err
    }
    return res.json()
  },
  validateData: (name: string, mode: "auto" | "single" | "cross" = "auto") =>
    req(`/api/data/validate?name=${encodeURIComponent(name)}&mode=${mode}`),

  trainStart: (payload: { method: string; params: Record<string, any>; dry_run?: boolean }) =>
    req("/api/train/start", { method: "POST", body: JSON.stringify(payload) }),
  trainList: () => req("/api/train/list"),
  trainStatus: (id: string) => req(`/api/train/status/${id}`),
  trainStop: (id: string) => req(`/api/train/stop/${id}`, { method: "POST" }),
  // 完整日志下载：返回 text/plain，用 blob 触发浏览器保存（不复用 req 的 JSON 解析）
  trainLog: async (id: string): Promise<string> => {
    const res = await fetchWithTimeout(
      `${BASE}/api/train/log/${encodeURIComponent(id)}`,
      { headers: authHeaders() },
      DEFAULT_TIMEOUT_MS,
    )
    if (!res.ok) throw new Error(`日志下载失败: HTTP ${res.status}`)
    return res.text()
  },

  poolList: () => req("/api/pool/list"),
  poolDetail: (path: string) => req(`/api/pool/detail?path=${encodeURIComponent(path)}`),

  backtest: (payload: { expression: string; data?: string; params: Record<string, any> }) =>
    req("/api/backtest/run", { method: "POST", body: JSON.stringify(payload) }, 60000),

  compare: () => req("/api/methods/compare"),

  // 稳健性检验（PBO / Deflated Sharpe Ratio）
  robustnessAnalyze: (payload: { returns: any; n_trials?: number; n_splits?: number; annualization?: number; max_combinations?: number }) =>
    req("/api/robustness/analyze", { method: "POST", body: JSON.stringify(payload) }, 60000),

  // 多市场规则与校验
  markets: () => req("/api/markets"),
  marketsValidate: (payload: { market: string; data?: string }) =>
    req("/api/markets/validate", { method: "POST", body: JSON.stringify(payload) }),
  marketsUpdate: (payload: { code: string; changes: Record<string, any> }) =>
    req("/api/markets/update", { method: "POST", body: JSON.stringify(payload) }),
  marketsReset: (payload: { code?: string } = {}) =>
    req("/api/markets/reset", { method: "POST", body: JSON.stringify(payload) }),

  // 撮合与市场冲击标定
  executionSimulate: (payload: Record<string, any>) =>
    req("/api/execution/simulate", { method: "POST", body: JSON.stringify(payload) }),
  executionCalibrate: (payload: { trades: any[]; participation_col?: string; slippage_col?: string }) =>
    req("/api/execution/calibrate", { method: "POST", body: JSON.stringify(payload) }),

  // 公司行为与历史股票池（幸存者偏差校正）
  corporateActionsApply: (payload: Record<string, any>) =>
    req("/api/data/corporate_actions/apply", { method: "POST", body: JSON.stringify(payload) }),
  universeApply: (payload: Record<string, any>) =>
    req("/api/data/universe/apply", { method: "POST", body: JSON.stringify(payload) }),

  // 因子知识库
  knowledgeList: (params?: { category?: string; tag?: string; query?: string; limit?: number }) => {
    const q = new URLSearchParams()
    if (params?.category) q.set("category", params.category)
    if (params?.tag) q.set("tag", params.tag)
    if (params?.query) q.set("query", params.query)
    if (params?.limit) q.set("limit", String(params.limit))
    const qs = q.toString()
    return req(`/api/knowledge/list${qs ? `?${qs}` : ""}`)
  },
  knowledgeSearch: (payload: { query?: string; limit?: number; category?: string; tag?: string }) =>
    req("/api/knowledge/search", { method: "POST", body: JSON.stringify(payload) }),
  knowledgeAdd: (payload: Record<string, any>) =>
    req("/api/knowledge/add", { method: "POST", body: JSON.stringify(payload) }),
  knowledgeUpdate: (id: string, payload: Record<string, any>) =>
    req(`/api/knowledge/update/${encodeURIComponent(id)}`, { method: "POST", body: JSON.stringify(payload) }),
  knowledgeDelete: (id: string) =>
    req(`/api/knowledge/${encodeURIComponent(id)}`, { method: "DELETE" }),
  knowledgeImportPool: (payload: { pool?: Record<string, any>; path?: string }) =>
    req("/api/knowledge/import_pool", { method: "POST", body: JSON.stringify(payload) }),
  knowledgeStats: () => req("/api/knowledge/stats"),

  // 实验注册表（只读浏览训练产出）
  experimentsList: (params?: { limit?: number; status?: string; query?: string }) => {
    const q = new URLSearchParams()
    if (params?.limit) q.set("limit", String(params.limit))
    if (params?.status) q.set("status", params.status)
    if (params?.query) q.set("query", params.query)
    const qs = q.toString()
    return req(`/api/experiments${qs ? `?${qs}` : ""}`)
  },
  experimentDetail: (path: string) =>
    req(`/api/experiments/detail?path=${encodeURIComponent(path)}`),
  knowledgeExport: () => req("/api/knowledge/export"),

  // 异步任务队列
  queueStatus: (limit = 50) => req(`/api/queue/status?limit=${limit}`),
  queueSubmit: (payload: { job_type: string; payload: Record<string, any>; priority?: number }) =>
    req("/api/queue/submit", { method: "POST", body: JSON.stringify(payload) }),
  queueJob: (id: string) => req(`/api/queue/job/${encodeURIComponent(id)}`),
  queueCancel: (id: string) => req(`/api/queue/cancel/${encodeURIComponent(id)}`, { method: "POST" }),
}

export type Catalog = {
  operators: { name: string; arity: number; kind: string; desc: string; enabled: boolean }[]
  features: { name: string; key: string; desc: string }[]
  delta_times: number[]
  constants: number[]
  global_config: Record<string, any>
  pool_types: { key: string; name: string; desc: string }[]
  policy_options: { value: string; label: string }[]
  methods: MethodDef[]
  backtest_params: ParamDef[]
  data_gen_params: ParamDef[]
  fuyao_fetch_params: ParamDef[]
  fuyao_search_params: ParamDef[]
  evaluate_params: ParamDef[]
  expression_presets: { name: string; expr: string }[]
  markets: MarketDef[]
  market_rule_fields: ParamDef[]
  experiment_params: ParamDef[]
  execution_params: ParamDef[]
  order_params: ParamDef[]
  calibration_params: ParamDef[]
  robustness_params: ParamDef[]
  governance_params: ParamDef[]
  knowledge_params: ParamDef[]
  queue_params: ParamDef[]
  market_validate_params: ParamDef[]
  knowledge_categories: { key: string; name: string }[]
  queue_config: { max_workers: number; max_size: number; types: string[] }
  project: Record<string, string>
}

export type MarketDef = {
  code: string; name: string; currency: string; timezone: string
  session: string; settlement: string; lot_size: number
  price_limit_pct: number | null; short_sell: boolean
  commission_rate: number; min_commission: number
  stamp_duty_rate: number; transfer_fee_rate: number
  holidays: string[]
}

export type GlobalConfigItem = {
  type: string; default: any; value: any; desc: string; editable: boolean
  min?: number; max?: number; step?: number; nullable?: boolean
}

export type ParamDef = {
  key: string; label: string; type: string; default: any; desc: string
  required?: boolean; options?: string[]; option_labels?: Record<string, string>
  showWhen?: Record<string, any[]>; sensitive?: boolean
  min?: number; max?: number; step?: number; nullable?: boolean
}

export type MethodDef = {
  key: string; name: string; tag: string; category: "mining" | "baseline"
  color: string; desc: string; entry: string; params: ParamDef[]
}

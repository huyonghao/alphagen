import { describe, it, expect, vi, beforeEach } from "vitest"
import { render, screen, waitFor, fireEvent } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import Research from "./Research"
import { api } from "@/lib/api"

vi.mock("@/lib/api", () => ({
  api: {
    catalog: vi.fn(),
    markets: vi.fn(),
    knowledgeList: vi.fn(),
    knowledgeAdd: vi.fn(),
    knowledgeDelete: vi.fn(),
    knowledgeExport: vi.fn(),
    queueStatus: vi.fn(),
    queueSubmit: vi.fn(),
    queueCancel: vi.fn(),
    robustnessAnalyze: vi.fn(),
    executionSimulate: vi.fn(),
    executionCalibrate: vi.fn(),
    corporateActionsApply: vi.fn(),
    universeApply: vi.fn(),
    marketsValidate: vi.fn(),
    marketsUpdate: vi.fn(),
    marketsReset: vi.fn(),
    knowledgeSearch: vi.fn(),
    knowledgeUpdate: vi.fn(),
    knowledgeImportPool: vi.fn(),
    knowledgeStats: vi.fn(),
    queueJob: vi.fn(),
    experimentsList: vi.fn(),
    experimentDetail: vi.fn(),
  },
}))

const mockCatalog = {
  execution_params: [
    { key: "market", label: "交易市场", type: "select", default: "CN", options: ["CN", "HK", "US"] },
    { key: "participation_rate", label: "最大参与率", type: "float", default: 0.1, step: 0.01 },
    { key: "allow_partial", label: "允许部分成交", type: "bool", default: true },
    { key: "impact_eta", label: "冲击系数 eta", type: "float", default: 0.0, step: 0.5 },
  ],
  order_params: [
    { key: "symbol", label: "标的", type: "str", default: "ASSET" },
    { key: "side", label: "方向", type: "select", default: "buy", options: ["buy", "sell"] },
    { key: "order_type", label: "订单类型", type: "select", default: "market", options: ["market", "limit"] },
    { key: "quantity", label: "数量", type: "float", default: 100 },
  ],
  calibration_params: [
    { key: "participation_col", label: "参与率列名", type: "str", default: "participation" },
    { key: "slippage_col", label: "滑点列名", type: "str", default: "slippage_bps" },
  ],
  robustness_params: [
    { key: "annualization", label: "年化交易日", type: "int", default: 252 },
    { key: "n_splits", label: "CSCV 分块数", type: "int", default: 8 },
    { key: "n_trials", label: "多重检验次数", type: "int", default: 4 },
    { key: "max_combinations", label: "CSCV 最大组合数", type: "int", default: 2000 },
  ],
  governance_params: [
    { key: "corporate_method", label: "公司行为复权方式", type: "select", default: "forward", options: ["forward", "backward"] },
    { key: "universe_adjustment", label: "股票池复权方式", type: "select", default: "forward", options: ["forward", "backward"] },
    { key: "output", label: "输出文件名", type: "str", default: "" },
  ],
  knowledge_params: [
    { key: "source", label: "来源", type: "select", default: "manual", options: ["manual", "pool"] },
    { key: "limit", label: "列表上限", type: "int", default: 200 },
  ],
  queue_params: [
    { key: "job_type", label: "任务类型", type: "select", default: "robustness", options: ["backtest", "robustness", "knowledge_export"] },
    { key: "priority", label: "优先级", type: "int", default: 0 },
    { key: "limit", label: "任务列表上限", type: "int", default: 50 },
  ],
  market_validate_params: [
    { key: "market", label: "校验市场", type: "select", default: "CN", options: ["CN", "HK", "US"] },
    { key: "data", label: "数据文件名", type: "str", default: "" },
  ],
  experiment_params: [
    { key: "limit", label: "返回条数上限", type: "int", default: 50 },
    { key: "status", label: "状态筛选", type: "select", default: "", options: ["", "completed"] },
    { key: "query", label: "关键字", type: "str", default: "" },
  ],
  market_rule_fields: [
    { key: "lot_size", label: "最小交易单位", type: "int", default: 100, min: 1, max: 1000000 },
    { key: "commission_rate", label: "佣金率", type: "float", default: 0.0003, min: 0, max: 0.01 },
    { key: "price_limit_pct", label: "涨跌停幅度(空=无限制)", type: "float", default: null, nullable: true },
  ],
  markets: [{ code: "CN", name: "中国 A 股" }],
  knowledge_categories: [{ key: "momentum", name: "动量趋势" }],
}

function setupMocks() {
  ;(api.catalog as any).mockResolvedValue(mockCatalog)
  ;(api.markets as any).mockResolvedValue({ items: [{ code: "CN", name: "中国 A 股", currency: "CNY", settlement: "T+1", lot_size: 100, price_limit_pct: 0.1 }] })
  ;(api.knowledgeList as any).mockResolvedValue({ items: [], stats: { total: 0 }, })
  ;(api.queueStatus as any).mockResolvedValue({ stats: { queued: 0, running: 0, total: 1 }, jobs: [{ id: "job1", type: "robustness", status: "succeeded", priority: 0, created_at: "2026-01-01" }] })
  ;(api.experimentsList as any).mockResolvedValue({
    ok: true, total: 1, counts: { completed: 1 },
    items: [{
      path: "20191231/run_a/experiment.json", run_dir: "20191231/run_a", status: "completed",
      started_at: "2026-01-01T00:00:00Z", finished_at: "2026-01-01T01:00:00Z",
      parameters: { algorithm: "single_asset_rl", mode: "single" },
      fingerprints: { parameters_sha256: "abcdef1234567890" }, result: { ic: 0.05 }, error: null,
    }],
  })
  ;(api.experimentDetail as any).mockResolvedValue({
    ok: true, path: "20191231/run_a/experiment.json", manifest: { status: "completed", result: { ic: 0.05 } },
  })
}

describe("Research 页面", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    setupMocks()
  })

  it("渲染稳健性页并按标签懒加载数据", async () => {
    render(<MemoryRouter><Research /></MemoryRouter>)
    expect(screen.getByText("PBO / Deflated Sharpe Ratio")).toBeInTheDocument()
    await waitFor(() => expect(api.catalog).toHaveBeenCalled())
    // 仅激活的标签页才会触发其数据加载，避免首屏并发请求所有面板
    expect(api.markets).not.toHaveBeenCalled()
    expect(api.knowledgeList).not.toHaveBeenCalled()
    expect(api.queueStatus).not.toHaveBeenCalled()
    fireEvent.mouseDown(screen.getByText("因子知识库"))
    fireEvent.click(screen.getByText("因子知识库"))
    await waitFor(() => expect(api.knowledgeList).toHaveBeenCalled())
  })

  it("填入真实收益并运行稳健性检验展示结果", async () => {
    ;(api.robustnessAnalyze as any).mockResolvedValue({
      result: {
        pbo: { pbo: 0.42, n_splits: 8, n_combinations: 70, degradation_slope: -0.5, mean_is_sharpe: 0.2, mean_oos_sharpe: 0.05 },
        dsr: { deflated_sharpe: 0.91, significant: false, sharpe: 1.2, expected_max_sharpe: 0.8, haircut: 0.4, skew: 0, kurtosis: 3 },
      },
    })
    render(<MemoryRouter><Research /></MemoryRouter>)
    await waitFor(() => expect(screen.getByText("多重检验次数")).toBeInTheDocument())
    // 不提供"示例收益"自动填充；由调用方粘贴真实收益 JSON 作为输入
    const textarea = document.querySelector("textarea") as HTMLTextAreaElement
    fireEvent.change(textarea, { target: { value: "[[0.001,-0.002,0.003,0.001,0.002,-0.001,0.004,0.0005]]" } })
    expect(textarea.value.length).toBeGreaterThan(10)
    fireEvent.click(screen.getByText("运行检验"))
    await waitFor(() => expect(api.robustnessAnalyze).toHaveBeenCalled())
    expect(api.robustnessAnalyze).toHaveBeenCalledWith(expect.objectContaining({
      n_trials: 4, n_splits: 8, annualization: 252, max_combinations: 2000,
    }))
    await waitFor(() => expect(screen.getByText("0.42")).toBeInTheDocument())
    expect(screen.getByText("0.91")).toBeInTheDocument()
  })

  it("知识库新增调用接口并刷新列表", async () => {
    ;(api.knowledgeAdd as any).mockResolvedValue({ item: { id: "k1" } })
    render(<MemoryRouter><Research /></MemoryRouter>)
    fireEvent.mouseDown(screen.getByText("因子知识库"))
    fireEvent.click(screen.getByText("因子知识库"))
    await waitFor(() => expect(screen.getByText("新增因子条目")).toBeInTheDocument())
    expect((screen.getByText("加入知识库").closest("button") as HTMLButtonElement).disabled).toBe(true)
    fireEvent.change(screen.getByPlaceholderText("因子名称"), { target: { value: "动量" } })
    fireEvent.change(screen.getByPlaceholderText(/^表达式/), { target: { value: "$close" } })
    fireEvent.click(screen.getByText("加入知识库"))
    await waitFor(() => expect(api.knowledgeAdd).toHaveBeenCalledWith(expect.objectContaining({ name: "动量", expression: "$close" })))
    await waitFor(() => expect((api.knowledgeList as any).mock.calls.length).toBeGreaterThanOrEqual(2))
  })

  it("队列页展示任务并支持提交异步任务", async () => {
    ;(api.queueSubmit as any).mockResolvedValue({ job: { id: "j2" } })
    render(<MemoryRouter><Research /></MemoryRouter>)
    // 稳健性任务要求先填入真实收益，不可使用合成示例；无数据时提交应被拦截
    fireEvent.mouseDown(screen.getByText("异步队列"))
    fireEvent.click(screen.getByText("异步队列"))
    await waitFor(() => expect(screen.getByText("job1")).toBeInTheDocument())
    fireEvent.click(screen.getByText("提交异步稳健性任务"))
    await waitFor(() => expect(screen.getByText(/请先在「稳健性检验」标签填入真实收益数据/)).toBeInTheDocument())
    expect(api.queueSubmit).not.toHaveBeenCalled()
    // 切回稳健性检验标签，填入真实收益 JSON（不使用合成示例）
    fireEvent.mouseDown(screen.getByText("稳健性检验"))
    fireEvent.click(screen.getByText("稳健性检验"))
    const textarea = await waitFor(() => document.querySelector("textarea") as HTMLTextAreaElement)
    fireEvent.change(textarea, { target: { value: "[[0.001,-0.002,0.003,0.001]]" } })
    // 再次切到队列标签提交，任务才真正入队
    fireEvent.mouseDown(screen.getByText("异步队列"))
    fireEvent.click(screen.getByText("异步队列"))
    fireEvent.click(screen.getByText("提交异步稳健性任务"))
    await waitFor(() => expect(api.queueSubmit).toHaveBeenCalledWith(expect.objectContaining({ job_type: "robustness" })))
  })

  it("队列提交 backtest 任务时带完整默认参数 payload", async () => {
    ;(api.queueSubmit as any).mockResolvedValue({ job: { id: "j3" } })
    render(<MemoryRouter><Research /></MemoryRouter>)
    await waitFor(() => expect(screen.getByText("异步队列")).toBeInTheDocument())
    fireEvent.mouseDown(screen.getByText("异步队列"))
    fireEvent.click(screen.getByText("异步队列"))
    await waitFor(() => expect(screen.getByText("job1")).toBeInTheDocument())
    const selects = Array.from(document.querySelectorAll("select"))
    const jobSelect = selects.find((el) => Array.from(el.options).some((o) => o.value === "backtest")) as HTMLSelectElement
    expect(jobSelect).toBeTruthy()
    fireEvent.change(jobSelect, { target: { value: "backtest" } })
    fireEvent.click(screen.getByText("提交异步稳健性任务"))
    await waitFor(() => expect(api.queueSubmit).toHaveBeenCalledWith(expect.objectContaining({
      job_type: "backtest",
      payload: expect.objectContaining({ expression: "", data: "", params: expect.any(Object) }),
    })))
  })

  it("实验追踪页展示实验列表与详情", async () => {
    render(<MemoryRouter><Research /></MemoryRouter>)
    fireEvent.mouseDown(screen.getByText("实验追踪"))
    fireEvent.click(screen.getByText("实验追踪"))
    await waitFor(() => expect(screen.getByText("20191231/run_a")).toBeInTheDocument())
    expect(screen.getByText("single_asset_rl / single")).toBeInTheDocument()
    fireEvent.click(screen.getByText("详情"))
    await waitFor(() => expect(api.experimentDetail).toHaveBeenCalledWith("20191231/run_a/experiment.json"))
    await waitFor(() => expect(screen.getByText(/实验详情/)).toBeInTheDocument())
  })

  it("支持维护市场规则并调用更新/重置接口", async () => {
    ;(api.marketsUpdate as any).mockResolvedValue({ ok: true, items: [] })
    ;(api.marketsReset as any).mockResolvedValue({ ok: true, items: [] })
    render(<MemoryRouter><Research /></MemoryRouter>)
    await waitFor(() => expect(screen.getByText("PBO / Deflated Sharpe Ratio")).toBeInTheDocument())
    fireEvent.mouseDown(screen.getByText("市场与撮合"))
    fireEvent.click(screen.getByText("市场与撮合"))
    await waitFor(() => expect(screen.getByText("最小交易单位")).toBeInTheDocument())
    const label = screen.getByText("最小交易单位")
    const input = label.parentElement!.querySelector("input") as HTMLInputElement
    fireEvent.change(input, { target: { value: "200" } })
    fireEvent.click(screen.getByText("保存市场规则"))
    await waitFor(() => expect(api.marketsUpdate).toHaveBeenCalledWith(expect.objectContaining({
      code: "CN", changes: expect.objectContaining({ lot_size: 200 }),
    })))
    fireEvent.click(screen.getByText("重置该市场"))
    expect(screen.getByText("重置市场规则")).toBeInTheDocument()
    fireEvent.click(screen.getByText("确认重置"))
    await waitFor(() => expect(api.marketsReset).toHaveBeenCalledWith({ code: "CN" }))
  })

  it("市场校验与执行模拟调用接口", async () => {
    ;(api.executionSimulate as any).mockResolvedValue({
      result: { fills: [], summary: { n_fills: 1, n_orders: 1, notional: 1000, total_fees: 5, impact_cost: 0, slippage_cost: 0.2, fill_ratio: 1 }, market: "CN" },
    })
    render(<MemoryRouter><Research /></MemoryRouter>)
    fireEvent.mouseDown(screen.getByText("市场与撮合"))
    fireEvent.click(screen.getByText("市场与撮合"))
    await waitFor(() => expect(screen.getByText("撮合模拟")).toBeInTheDocument())
    expect(screen.getByText("允许部分成交")).toBeInTheDocument()
    expect(screen.getByText("冲击系数 eta")).toBeInTheDocument()
    fireEvent.click(screen.getByText("模拟撮合"))
    await waitFor(() => expect(api.executionSimulate).toHaveBeenCalled())
    expect(api.executionSimulate).toHaveBeenCalledWith(expect.objectContaining({
      config: expect.objectContaining({ allow_partial: true, impact_eta: 0, market: "CN" }),
    }))
    await waitFor(() => expect(screen.getByText(/成交 1\/1/)).toBeInTheDocument())
  })

  it("从表达式页收藏：切换到知识库并预填表达式", async () => {
    render(
      <MemoryRouter initialEntries={[{ pathname: "/research", state: { kb: { name: "动量因子", expression: "Sub($close,$open)" } } }]}>
        <Research />
      </MemoryRouter>
    )
    await waitFor(() => expect(screen.getByText("新增因子条目")).toBeInTheDocument())
    expect((screen.getByPlaceholderText("因子名称") as HTMLInputElement).value).toBe("动量因子")
    expect((screen.getByPlaceholderText(/^表达式/) as HTMLInputElement).value).toBe("Sub($close,$open)")
  })
})

import { describe, it, expect, vi, beforeEach } from "vitest"
import { render, screen, waitFor, fireEvent } from "@testing-library/react"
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
  },
}))

const mockCatalog = {
  execution_params: [
    { key: "market", label: "交易市场", type: "select", default: "CN", options: ["CN", "HK", "US"] },
    { key: "participation_rate", label: "最大参与率", type: "float", default: 0.1, step: 0.01 },
  ],
  knowledge_categories: [{ key: "momentum", name: "动量趋势" }],
}

function setupMocks() {
  ;(api.catalog as any).mockResolvedValue(mockCatalog)
  ;(api.markets as any).mockResolvedValue({ items: [{ code: "CN", name: "中国 A 股", currency: "CNY", settlement: "T+1", lot_size: 100, price_limit_pct: 0.1 }] })
  ;(api.knowledgeList as any).mockResolvedValue({ items: [], stats: { total: 0 }, })
  ;(api.queueStatus as any).mockResolvedValue({ stats: { queued: 0, running: 0, total: 1 }, jobs: [{ id: "job1", type: "robustness", status: "succeeded", priority: 0, created_at: "2026-01-01" }] })
}

describe("Research 页面", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    setupMocks()
  })

  it("渲染稳健性页并调用初始接口", async () => {
    render(<Research />)
    expect(screen.getByText("PBO / Deflated Sharpe Ratio")).toBeInTheDocument()
    await waitFor(() => expect(api.markets).toHaveBeenCalled())
    expect(api.knowledgeList).toHaveBeenCalled()
    expect(api.queueStatus).toHaveBeenCalled()
    await waitFor(() => expect(api.catalog).toHaveBeenCalled())
  })

  it("填入示例收益并运行稳健性检验展示结果", async () => {
    ;(api.robustnessAnalyze as any).mockResolvedValue({
      result: {
        pbo: { pbo: 0.42, n_splits: 8, n_combinations: 70, degradation_slope: -0.5, mean_is_sharpe: 0.2, mean_oos_sharpe: 0.05 },
        dsr: { deflated_sharpe: 0.91, significant: false, sharpe: 1.2, expected_max_sharpe: 0.8, haircut: 0.4, skew: 0, kurtosis: 3 },
      },
    })
    render(<Research />)
    fireEvent.click(screen.getByText("填入示例收益"))
    const textarea = document.querySelector("textarea") as HTMLTextAreaElement
    expect(textarea.value.length).toBeGreaterThan(10)
    fireEvent.click(screen.getByText("运行检验"))
    await waitFor(() => expect(api.robustnessAnalyze).toHaveBeenCalled())
    await waitFor(() => expect(screen.getByText("0.42")).toBeInTheDocument())
    expect(screen.getByText("0.91")).toBeInTheDocument()
  })

  it("知识库新增调用接口并刷新列表", async () => {
    ;(api.knowledgeAdd as any).mockResolvedValue({ item: { id: "k1" } })
    render(<Research />)
    fireEvent.mouseDown(screen.getByText("因子知识库"))
    fireEvent.click(screen.getByText("因子知识库"))
    await waitFor(() => expect(screen.getByText("新增因子条目")).toBeInTheDocument())
    fireEvent.change(screen.getByPlaceholderText("因子名称"), { target: { value: "动量" } })
    fireEvent.change(screen.getByPlaceholderText(/^表达式/), { target: { value: "$close" } })
    fireEvent.click(screen.getByText("加入知识库"))
    await waitFor(() => expect(api.knowledgeAdd).toHaveBeenCalledWith(expect.objectContaining({ name: "动量", expression: "$close" })))
    await waitFor(() => expect((api.knowledgeList as any).mock.calls.length).toBeGreaterThanOrEqual(2))
  })

  it("队列页展示任务并支持提交异步任务", async () => {
    ;(api.queueSubmit as any).mockResolvedValue({ job: { id: "j2" } })
    render(<Research />)
    fireEvent.mouseDown(screen.getByText("异步队列"))
    fireEvent.click(screen.getByText("异步队列"))
    await waitFor(() => expect(screen.getByText("job1")).toBeInTheDocument())
    fireEvent.click(screen.getByText("提交异步稳健性任务"))
    await waitFor(() => expect(api.queueSubmit).toHaveBeenCalledWith(expect.objectContaining({ job_type: "robustness" })))
  })

  it("市场校验与执行模拟调用接口", async () => {
    ;(api.executionSimulate as any).mockResolvedValue({
      result: { fills: [], summary: { n_fills: 1, n_orders: 1, notional: 1000, total_fees: 5, impact_cost: 0, slippage_cost: 0.2, fill_ratio: 1 }, market: "CN" },
    })
    render(<Research />)
    fireEvent.mouseDown(screen.getByText("市场与撮合"))
    fireEvent.click(screen.getByText("市场与撮合"))
    await waitFor(() => expect(screen.getByText("撮合模拟")).toBeInTheDocument())
    fireEvent.click(screen.getByText("模拟撮合"))
    await waitFor(() => expect(api.executionSimulate).toHaveBeenCalled())
    await waitFor(() => expect(screen.getByText(/成交 1\/1/)).toBeInTheDocument())
  })
})

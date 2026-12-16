import { describe, it, expect, vi, beforeEach } from "vitest"
import { render, screen, waitFor, fireEvent } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import Expression from "./Expression"
import { api } from "@/lib/api"

vi.mock("@/lib/api", () => ({
  api: {
    catalog: vi.fn(),
    dataList: vi.fn(),
    parse: vi.fn(),
    evaluate: vi.fn(),
  },
}))

const mockCatalog = {
  operators: [],
  features: [],
  delta_times: [5, 10, 20],
  constants: [0, 1],
  expression_presets: [],
  evaluate_params: [
    { key: "target_horizon", label: "预测周期(根K线)", type: "int", default: 5, min: 1, max: 60, step: 1, desc: "预测周期" },
    { key: "ic_period", label: "IC 平滑周期", type: "int", default: 20, min: 1, max: 120, step: 1, desc: "IC 周期" },
    { key: "max_backtrack_days", label: "数据回看天数", type: "int", default: 60, min: 20, max: 120, step: 5, desc: "回看" },
    { key: "train_end", label: "评价截止日", type: "str", default: "", desc: "截止日" },
  ],
}

describe("Expression 页面", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    ;(api.catalog as any).mockResolvedValue(mockCatalog)
    ;(api.dataList as any).mockResolvedValue({ items: [] })
    ;(api.parse as any).mockResolvedValue({ ok: true, expression: "Close" })
    ;(api.evaluate as any).mockResolvedValue({
      ok: true, expression: "Close", n_days: 120, ic: 0.08, rank_ic: 0.11, icir: 0.45,
      ic_tstat: 2.37, ic_periods: 6,
      ic_series: [0.05, 0.09], factor_min: 1.0, factor_max: 2.0, factor_mean: 1.5,
    })
  })

  it("评价参数由 catalog 动态渲染并透传到后端，展示完整输出", async () => {
    render(<MemoryRouter><Expression /></MemoryRouter>)
    await waitFor(() => expect(screen.getByText("预测周期(根K线)")).toBeInTheDocument())
    expect(screen.getByText("IC 平滑周期")).toBeInTheDocument()
    expect(screen.getByText("评价截止日")).toBeInTheDocument()
    const label = screen.getByText("预测周期(根K线)")
    const input = label.parentElement!.querySelector("input") as HTMLInputElement
    fireEvent.change(input, { target: { value: "10" } })
    fireEvent.click(screen.getByText("运行评估"))
    await waitFor(() => expect(api.evaluate).toHaveBeenCalledWith(expect.objectContaining({
      expression: expect.any(String), target_horizon: 10, ic_period: 20,
      max_backtrack_days: 60, train_end: "",
    })))
    await waitFor(() => expect(screen.getByText("评估完整输出")).toBeInTheDocument())
    expect(screen.getByText("0.11")).toBeInTheDocument()
    expect(screen.getByText("NW t 统计量")).toBeInTheDocument()
    expect(screen.getByText("2.37")).toBeInTheDocument()
  })

  it("算子支持搜索，并在光标位置插入表达式", async () => {
    ;(api.catalog as any).mockResolvedValue({
      ...mockCatalog,
      operators: [
        { name: "TsMean", arity: 2, kind: "rolling", desc: "滚动均值", enabled: true },
        { name: "Rank", arity: 1, kind: "unary", desc: "横截面排名", enabled: true },
      ],
      features: [{ name: "$close", key: "close", desc: "收盘价" }],
    })
    render(<MemoryRouter><Expression /></MemoryRouter>)
    await waitFor(() => expect(screen.getByText("TsMean")).toBeInTheDocument())
    expect(screen.getByText("滚动均值")).toBeInTheDocument()

    const search = screen.getByLabelText("搜索算子")
    fireEvent.change(search, { target: { value: "排名" } })
    expect(screen.queryByText("TsMean")).toBeNull()
    expect(screen.getByText("Rank")).toBeInTheDocument()
    fireEvent.change(search, { target: { value: "滚动" } })

    const textarea = screen.getByLabelText("Alpha 表达式") as HTMLTextAreaElement
    fireEvent.change(textarea, { target: { value: "Add($close,$open)" } })
    textarea.setSelectionRange(16, 16)
    fireEvent.click(screen.getByText("TsMean"))
    expect(textarea.value).toBe("Add($close,$open TsMean)")
  })

  it("按中文类别搜索算子时不误报空状态", async () => {
    ;(api.catalog as any).mockResolvedValue({
      ...mockCatalog,
      operators: [
        { name: "TsMean", arity: 2, kind: "rolling", desc: "滚动均值", enabled: true },
        { name: "Rank", arity: 1, kind: "unary", desc: "横截面排名", enabled: true },
      ],
    })
    render(<MemoryRouter><Expression /></MemoryRouter>)
    await waitFor(() => expect(screen.getByText("TsMean")).toBeInTheDocument())

    const search = screen.getByLabelText("搜索算子")
    // "滚动" 是 rolling 类别的中文标签：命中 TsMean，且不应出现「没有匹配的算子」
    fireEvent.change(search, { target: { value: "滚动" } })
    expect(screen.getByText("TsMean")).toBeInTheDocument()
    expect(screen.queryByText("没有匹配的算子")).toBeNull()

    // 真正无匹配时才提示空状态
    fireEvent.change(search, { target: { value: "zzz-不存在的算子" } })
    expect(screen.getByText("没有匹配的算子")).toBeInTheDocument()
  })
})

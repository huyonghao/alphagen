import { describe, it, expect, vi, beforeEach } from "vitest"
import { render, screen, waitFor } from "@testing-library/react"
import Compare, { icChartMethods, returnChartMethods } from "./Compare"
import { api } from "@/lib/api"

vi.mock("@/lib/api", () => ({
  api: { compare: vi.fn() },
}))

describe("Compare 页面", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    ;(api.compare as any).mockResolvedValue({
      note: "对比说明",
      items: [
        { method: "RL", tag: "single_asset", category: "mining", ic: 0.13, rank_ic: 0.16, total_return: 0.23, max_drawdown: -0.09, has_real_data: true, speed: "中", single_asset: true, cross_section: true, is_baseline: false, color: "#2563eb", needs_qlib: false },
        { method: "Naive", tag: "naive", category: "baseline", ic: 0, rank_ic: 0, total_return: null, max_drawdown: null, has_real_data: true, speed: "快", single_asset: true, cross_section: true, is_baseline: true, color: "#64748b", needs_qlib: false },
      ],
    })
  })

  it("展示 RankIC 列与完整 JSON 输出", async () => {
    render(<Compare />)
    await waitFor(() => expect(screen.getByText("对比说明")).toBeInTheDocument())
    expect(screen.getByText("RankIC")).toBeInTheDocument()
    // IC/RankIC 统一 4 位小数，不泄露浮点长尾
    expect(screen.getByText("0.1600")).toBeInTheDocument()
    expect(screen.getByText("0.1300")).toBeInTheDocument()
    expect(screen.getByText("完整对比输出")).toBeInTheDocument()
  })

  it("IC 图纳入只有 IC 或只有 RankIC 的方法，排除 Naive 与全空", () => {
    const items = [
      { tag: "single_asset", ic: 0.13, rank_ic: null },
      { tag: "gp", ic: null, rank_ic: 0.05 },
      { tag: "llm", ic: null, rank_ic: null },
      { tag: "naive", ic: 0, rank_ic: 0 },
    ]
    const tags = icChartMethods(items).map((d) => d.tag)
    expect(tags).toEqual(["single_asset", "gp"])
  })

  it("收益图纳入只有总收益或只有回撤的方法", () => {
    const items = [
      { tag: "single_asset", total_return: 0.23, max_drawdown: null },
      { tag: "gp", total_return: null, max_drawdown: -0.09 },
      { tag: "llm", total_return: null, max_drawdown: null },
    ]
    const tags = returnChartMethods(items).map((d) => d.tag)
    expect(tags).toEqual(["single_asset", "gp"])
  })

  it("仅有收益无 IC 时，IC 图单独显示空状态而非空坐标轴", async () => {
    ;(api.compare as any).mockResolvedValue({
      note: "部分产物",
      items: [
        { method: "RL", tag: "single_asset", category: "mining", ic: null, rank_ic: null, total_return: 0.23, max_drawdown: -0.09, has_real_data: true, speed: "中", single_asset: true, cross_section: true, is_baseline: false, color: "#2563eb" },
      ],
    })
    render(<Compare />)
    await waitFor(() => expect(screen.getByText("暂无 IC 实测数据")).toBeInTheDocument())
  })

  it("仅有 IC 无收益时，收益图单独显示空状态而非空坐标轴", async () => {
    ;(api.compare as any).mockResolvedValue({
      note: "部分产物",
      items: [
        { method: "RL", tag: "single_asset", category: "mining", ic: 0.13, rank_ic: 0.16, total_return: null, max_drawdown: null, has_real_data: true, speed: "中", single_asset: true, cross_section: true, is_baseline: false, color: "#2563eb" },
      ],
    })
    render(<Compare />)
    await waitFor(() => expect(screen.getByText("暂无收益实测数据")).toBeInTheDocument())
  })

  it("无任何真实产物时展示空状态，不填充示意数据", async () => {
    ;(api.compare as any).mockResolvedValue({
      note: "尚无真实训练产物",
      items: [
        { method: "RL", tag: "single_asset", category: "mining", ic: null, rank_ic: null, total_return: null, max_drawdown: null, has_real_data: false, speed: "中", single_asset: true, cross_section: true, is_baseline: false, color: "#2563eb" },
        { method: "GP", tag: "gp", category: "mining", ic: null, rank_ic: null, total_return: null, max_drawdown: null, has_real_data: false, speed: "快", single_asset: true, cross_section: true, is_baseline: false, color: "#ea580c" },
      ],
    })
    render(<Compare />)
    await waitFor(() => expect(screen.getByText("暂无真实训练产物可供对比")).toBeInTheDocument())
    expect(screen.getByText("尚无真实训练产物")).toBeInTheDocument()
  })
})

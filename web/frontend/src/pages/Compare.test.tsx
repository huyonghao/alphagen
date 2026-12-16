import { describe, it, expect, vi, beforeEach } from "vitest"
import { render, screen, waitFor } from "@testing-library/react"
import Compare from "./Compare"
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
    expect(screen.getByText("0.16")).toBeInTheDocument()
    expect(screen.getByText("完整对比输出")).toBeInTheDocument()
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

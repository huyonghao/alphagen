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
        { method: "RL", tag: "single_asset", category: "mining", ic: 0.13, rank_ic: 0.16, total_return: 0.23, max_drawdown: -0.09, speed: "中", single_asset: true, cross_section: true, is_baseline: false, color: "#2563eb", needs_qlib: false },
        { method: "Naive", tag: "naive", category: "baseline", ic: 0, rank_ic: 0, total_return: 0.11, max_drawdown: -0.16, speed: "快", single_asset: true, cross_section: true, is_baseline: true, color: "#64748b", needs_qlib: false },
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
})

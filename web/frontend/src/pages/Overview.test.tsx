import { describe, it, expect, vi, beforeEach } from "vitest"
import { render, screen, waitFor } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import Overview from "./Overview"
import { api } from "@/lib/api"

vi.mock("@/lib/api", () => ({
  api: {
    systemStatus: vi.fn(),
    trainList: vi.fn(),
    poolList: vi.fn(),
    dataList: vi.fn(),
    backtest: vi.fn(),
    compare: vi.fn(),
  },
}))

describe("Overview 页面", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    ;(api.systemStatus as any).mockResolvedValue({ stats: { saved_pools: 1 }, deps: {}, device: "CPU" })
    ;(api.trainList as any).mockResolvedValue({ items: [] })
    ;(api.poolList as any).mockResolvedValue({ items: [] })
    ;(api.dataList as any).mockResolvedValue({ items: [] })
    ;(api.backtest as any).mockResolvedValue({ ok: true, equity: [1, 1.1] })
    ;(api.compare as any).mockResolvedValue({ items: [] })
  })

  it("无真实产物时 RankIC 对比显示空状态而非示意曲线", async () => {
    render(<MemoryRouter><Overview /></MemoryRouter>)
    await waitFor(() => expect(screen.getByText("已保存因子池")).toBeInTheDocument())
    expect(screen.getByText("暂无真实对比数据")).toBeInTheDocument()
    expect(screen.queryByText(/走势为示意/)).toBeNull()
  })
})

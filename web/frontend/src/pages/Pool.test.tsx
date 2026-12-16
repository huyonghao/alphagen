import { describe, it, expect, vi, beforeEach } from "vitest"
import { render, screen, waitFor } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import Pool from "./Pool"
import { api } from "@/lib/api"

vi.mock("@/lib/api", () => ({
  api: { poolList: vi.fn(), poolDetail: vi.fn() },
}))

describe("Pool 页面", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    ;(api.poolList as any).mockResolvedValue({
      items: [{ path: "run_20261216/gp_pool.json", name: "gp_pool.json", size: 2, best_ic: 0.08, total_return: 0.12, max_drawdown: -0.05, kind: "pool", method: "gp" }],
    })
    ;(api.poolDetail as any).mockResolvedValue({
      name: "gp_pool.json", kind: "pool", method: "gp", best_ic: 0.08, eval_cnt: 30,
      trade_metrics: { total_return: 0.12, annual_return: 0.09, sharpe: 0.75, max_drawdown: -0.05 },
      rows: [{ index: 0, expr: "Close", weight: 0.5, ic: 0.04 }],
    })
  })

  it("展示后端 trade_metrics 全部字段与完整输出 JSON", async () => {
    render(<MemoryRouter><Pool /></MemoryRouter>)
    await waitFor(() => expect(api.poolDetail).toHaveBeenCalled())
    await waitFor(() => expect(screen.getByText("交易指标")).toBeInTheDocument())
    expect(screen.getByText("9.00%")).toBeInTheDocument()
    expect(screen.getByText("0.75")).toBeInTheDocument()
    expect(screen.getByText("因子池完整输出")).toBeInTheDocument()
  })
})

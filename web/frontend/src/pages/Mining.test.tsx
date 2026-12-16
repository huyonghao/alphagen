import { describe, it, expect } from "vitest"
import { render, screen } from "@testing-library/react"
import { TaskOutput } from "./Mining"

describe("TaskOutput 任务全量输出", () => {
  it("展示任务元数据、结果 JSON 与完整任务 JSON", () => {
    render(<TaskOutput detail={{
      id: "t1", method: "single_asset_rl", status: "done", returncode: 0,
      error: null, result_parse_error: null, created_at: "2026-01-01",
      started_at: "2026-01-01T00:00:01", finished_at: "2026-01-01T00:01:00",
      timed_out: false, log_truncated: false, log_bytes: 1234,
      result: { best_ic: 0.123, pool_size: 10, expression: "Close" },
    }} />)
    expect(screen.getByText(/任务结果/)).toBeInTheDocument()
    expect(screen.getByText("0.123")).toBeInTheDocument()
    expect(screen.getByText("任务完整输出 JSON")).toBeInTheDocument()
    expect(screen.getByText("single_asset_rl")).toBeInTheDocument()
  })

  it("无结果时仍展示元数据与解析错误", () => {
    render(<TaskOutput detail={{ id: "t2", status: "failed", error: "boom", result_parse_error: "bad json" }} />)
    expect(screen.getByText("boom")).toBeInTheDocument()
    expect(screen.getByText("bad json")).toBeInTheDocument()
  })
})

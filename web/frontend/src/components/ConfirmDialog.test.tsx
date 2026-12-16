import { describe, it, expect, vi } from "vitest"
import { render, screen, fireEvent, waitFor } from "@testing-library/react"
import { ConfirmDialog } from "./ConfirmDialog"

describe("ConfirmDialog 二次确认", () => {
  it("点击取消触发 onCancel，不执行 onConfirm", () => {
    const onConfirm = vi.fn()
    const onCancel = vi.fn()
    render(<ConfirmDialog open title="删除条目" description="不可撤销" onConfirm={onConfirm} onCancel={onCancel} />)
    fireEvent.click(screen.getByText("取消"))
    expect(onCancel).toHaveBeenCalled()
    expect(onConfirm).not.toHaveBeenCalled()
  })

  it("确认后执行 onConfirm 并显示处理中", async () => {
    let resolve!: () => void
    const onConfirm = vi.fn(() => new Promise<void>((r) => { resolve = r }))
    render(<ConfirmDialog open title="重置" confirmLabel="确认重置" destructive onConfirm={onConfirm} onCancel={vi.fn()} />)
    fireEvent.click(screen.getByText("确认重置"))
    expect(screen.getByText("处理中…")).toBeInTheDocument()
    resolve()
    await waitFor(() => expect(onConfirm).toHaveBeenCalled())
  })
})

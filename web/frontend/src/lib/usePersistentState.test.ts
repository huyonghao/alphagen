import { describe, it, expect, beforeEach } from "vitest"
import { renderHook, act } from "@testing-library/react"
import { usePersistentState } from "./usePersistentState"

describe("usePersistentState 草稿持久化", () => {
  beforeEach(() => localStorage.clear())

  it("写入后重新挂载可恢复上次输入", () => {
    const first = renderHook(() => usePersistentState("draft.a", "默认"))
    expect(first.result.current[0]).toBe("默认")
    act(() => first.result.current[1]("修改后"))
    expect(localStorage.getItem("alphagen.v1.draft.a")).toBe(JSON.stringify("修改后"))
    first.unmount()

    const second = renderHook(() => usePersistentState("draft.a", "默认"))
    expect(second.result.current[0]).toBe("修改后")
  })

  it("损坏的存储值回退到默认值", () => {
    localStorage.setItem("alphagen.v1.bad", "{not-json")
    const { result } = renderHook(() => usePersistentState("bad", 42))
    expect(result.current[0]).toBe(42)
  })
})

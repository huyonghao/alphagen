import * as React from "react"

const PREFIX = "alphagen.v1."

function read<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(PREFIX + key)
    if (raw == null) return fallback
    return JSON.parse(raw) as T
  } catch {
    return fallback
  }
}

/**
 * 与 localStorage 同步的表单/界面状态：切页或刷新后保留用户输入，避免重复填写。
 * 仅用于非敏感草稿；API Key 等敏感字段不得使用。
 */
export function usePersistentState<T>(
  key: string,
  initial: T | (() => T)
): [T, React.Dispatch<React.SetStateAction<T>>] {
  const [value, setValue] = React.useState<T>(() =>
    read(key, typeof initial === "function" ? (initial as () => T)() : initial)
  )
  React.useEffect(() => {
    try {
      localStorage.setItem(PREFIX + key, JSON.stringify(value))
    } catch {
      /* 存储不可用或超限时忽略，不影响页面使用 */
    }
  }, [key, value])
  return [value, setValue]
}

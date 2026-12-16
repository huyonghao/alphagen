/**
 * FuyaoCard 单元测试：守护"同花顺 fuyao 获取 OHLCV"前端入口。
 * 覆盖：API Key 由前端本地维护（不查后端/不读环境变量）、掩码展示、
 *       catalog 动态参数渲染、标的检索回写 thscode、拉取回调与错误展示、
 *       sensitive 字段用 password 输入、缺 key 时本地拦截。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { FuyaoCard } from './Data'
import { api } from '@/lib/api'

vi.mock('@/lib/api', () => ({
  api: {
    fuyaoSearch: vi.fn(),
    fuyaoFetch: vi.fn(),
  },
}))

const params = [
  { key: 'thscode', label: '标的 thscode', type: 'str', default: '600519.SH' },
  { key: 'api_key', label: 'API Key（必填）', type: 'str', default: '', sensitive: true },
  { key: 'start', label: '起始日期', type: 'str', default: '2018-01-01' },
  { key: 'adjust', label: '复权方式', type: 'select', default: 'forward', options: ['forward', 'backward', 'none'], option_labels: { forward: '前复权' } },
  { key: 'fmt', label: '格式', type: 'select', default: 'csv', options: ['csv', 'parquet'] },
]

const baseValues = { thscode: '600519.SH', api_key: '', start: '2018-01-01', adjust: 'forward', fmt: 'csv' }

describe('FuyaoCard — API Key 前端本地维护', () => {
  beforeEach(() => vi.clearAllMocks())

  it('填入 key 时展示掩码，且提示仅本次使用', () => {
    const values = { ...baseValues, api_key: 'ghp_ABCDEF123456XYZ' }
    render(<FuyaoCard params={params as any} values={values} onChange={vi.fn()} onFetched={vi.fn()} />)
    expect(screen.getByText(/API Key 已填入/)).toBeInTheDocument()
    expect(screen.getByText(/ghp\*\*\*XYZ/)).toBeInTheDocument()
    expect(screen.getByText(/仅本次使用不保存/)).toBeInTheDocument()
  })

  it('未填 key 时提示前端填入，不提及环境变量名', () => {
    render(<FuyaoCard params={params as any} values={baseValues} onChange={vi.fn()} onFetched={vi.fn()} />)
    expect(screen.getByText(/请在下方填入 API Key/)).toBeInTheDocument()
    expect(screen.queryByText(/HITHINK_FINANCE_API_KEY/)).toBeNull()
  })

  it('短 key 掩码为 ***，不泄露原文', () => {
    render(<FuyaoCard params={params as any} values={{ ...baseValues, api_key: 'abc123' }} onChange={vi.fn()} onFetched={vi.fn()} />)
    expect(screen.getByText(/API Key 已填入（\*\*\*）/)).toBeInTheDocument()
    expect(screen.queryByText(/abc123/)).toBeNull()
  })

  it('sensitive 字段用 password 输入，placeholder 提示必填', () => {
    const { container } = render(<FuyaoCard params={params as any} values={baseValues} onChange={vi.fn()} onFetched={vi.fn()} />)
    const pw = container.querySelector('input[type="password"]') as HTMLInputElement
    expect(pw).not.toBeNull()
    expect(pw.placeholder).toContain('必填')
  })

  it('catalog 参数全部渲染（含 select 标签）', () => {
    render(<FuyaoCard params={params as any} values={baseValues} onChange={vi.fn()} onFetched={vi.fn()} />)
    expect(screen.getByText('标的 thscode')).toBeInTheDocument()
    expect(screen.getByText('起始日期')).toBeInTheDocument()
    expect(screen.getByText('复权方式')).toBeInTheDocument()
  })
})

describe('FuyaoCard — 交互', () => {
  beforeEach(() => vi.clearAllMocks())

  it('标的检索结果点击后回写 thscode', async () => {
    ;(api.fuyaoSearch as any).mockResolvedValue({
      items: [{ thscode: '600519.SH', name: '贵州茅台', asset_type: 'a-share' }],
    })
    const onChange = vi.fn()
    const values = { ...baseValues, api_key: 'front-key' }
    render(<FuyaoCard params={params as any} values={values} onChange={onChange} onFetched={vi.fn()} />)
    const input = screen.getByPlaceholderText('如：贵州茅台 / 510300 / CU2601')
    fireEvent.change(input, { target: { value: '茅台' } })
    fireEvent.click(screen.getByRole('button', { name: '检索标的' })) // search icon button
    await waitFor(() => expect(screen.getByText('贵州茅台')).toBeInTheDocument())
    expect(api.fuyaoSearch).toHaveBeenCalledWith('茅台', 'front-key', {})
    fireEvent.click(screen.getByText('贵州茅台'))
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ thscode: '600519.SH' }))
  })

  it('未填 key 时点击检索被本地拦截，不发请求', () => {
    render(<FuyaoCard params={params as any} values={baseValues} onChange={vi.fn()} onFetched={vi.fn()} />)
    fireEvent.change(screen.getByPlaceholderText('如：贵州茅台 / 510300 / CU2601'), { target: { value: '茅台' } })
    fireEvent.click(screen.getByRole('button', { name: '检索标的' }))
    expect(api.fuyaoSearch).not.toHaveBeenCalled()
    expect(screen.getByText(/请先在下方填入 API Key/)).toBeInTheDocument()
  })

  it('检索条数上限由 catalog.fuyao_search_params 驱动并随检索发送', async () => {
    ;(api.fuyaoSearch as any).mockResolvedValue({ items: [] })
    const values = { ...baseValues, api_key: 'front-key' }
    render(
      <FuyaoCard
        params={params as any}
        searchParams={[{ key: 'limit', label: '检索条数上限', type: 'int', default: 10, min: 1, max: 50, step: 1, desc: '上限' }] as any}
        values={values} onChange={vi.fn()} onFetched={vi.fn()}
      />
    )
    fireEvent.change(screen.getByPlaceholderText('如：贵州茅台 / 510300 / CU2601'), { target: { value: '茅台' } })
    const label = screen.getByText('检索条数上限')
    const input = label.parentElement!.querySelector('input') as HTMLInputElement
    fireEvent.change(input, { target: { value: '3' } })
    fireEvent.click(screen.getByRole('button', { name: '检索标的' }))
    await waitFor(() => expect(api.fuyaoSearch).toHaveBeenCalledWith('茅台', 'front-key', { limit: 3 }))
  })

  it('拉取成功触发 onFetched 回调', async () => {
    ;(api.fuyaoFetch as any).mockResolvedValue({ ok: true, name: 'kline.csv', report: { ok: true } })
    const onFetched = vi.fn()
    render(<FuyaoCard params={params as any} values={{ ...baseValues, api_key: 'front-key' }} onChange={vi.fn()} onFetched={onFetched} />)
    fireEvent.click(screen.getByText('拉取并保存'))
    await waitFor(() => expect(onFetched).toHaveBeenCalledWith(expect.objectContaining({ name: 'kline.csv' })))
  })

  it('拉取失败展示后端错误消息', async () => {
    ;(api.fuyaoFetch as any).mockRejectedValue(new Error('上游业务错误 code=2001'))
    render(<FuyaoCard params={params as any} values={{ ...baseValues, api_key: 'front-key' }} onChange={vi.fn()} onFetched={vi.fn()} />)
    fireEvent.click(screen.getByText('拉取并保存'))
    await waitFor(() => expect(screen.getByText(/2001/)).toBeInTheDocument())
  })

  it('业务失败 ok=false 也展示错误', async () => {
    ;(api.fuyaoFetch as any).mockResolvedValue({ ok: false, error: '未配置 API Key' })
    render(<FuyaoCard params={params as any} values={{ ...baseValues, api_key: 'front-key' }} onChange={vi.fn()} onFetched={vi.fn()} />)
    fireEvent.click(screen.getByText('拉取并保存'))
    await waitFor(() => expect(screen.getByText(/未配置 API Key/)).toBeInTheDocument())
  })

  it('支持多资产行情参数：showWhen 按资产类型/模式显示对应控件', () => {
    const fullParams = [
      ...params.filter((p) => !['adjust', 'start'].includes(p.key)),
      { key: 'start', label: '起始日期', type: 'str', default: '2022-01-01', showWhen: { mode: ['history'] } },
      { key: 'asset_type', label: '资产类型', type: 'select', default: 'a-share', options: ['a-share', 'a-share-index'] },
      { key: 'mode', label: '行情模式', type: 'select', default: 'history', options: ['history', 'snapshot', 'intraday'] },
      { key: 'batch', label: '批量面板', type: 'bool', default: false, showWhen: { mode: ['history'] } },
      { key: 'adjust', label: '复权方式', type: 'select', default: 'forward', options: ['forward', 'backward'], showWhen: { mode: ['history'], asset_type: ['a-share'] } },
      { key: 'session', label: '分时阶段', type: 'select', default: 'intraday', options: ['intraday'], showWhen: { mode: ['intraday'] } },
    ]
    const { rerender } = render(
      <FuyaoCard params={fullParams as any} values={{ ...baseValues, api_key: 'k', asset_type: 'a-share-index', mode: 'history' }}
        onChange={vi.fn()} onFetched={vi.fn()} />
    )
    expect(screen.getByText('批量面板')).toBeInTheDocument()
    expect(screen.queryByText('复权方式')).toBeNull() // 指数无复权参数
    expect(screen.queryByText('分时阶段')).toBeNull()

    rerender(
      <FuyaoCard params={fullParams as any} values={{ ...baseValues, api_key: 'k', asset_type: 'futures', mode: 'intraday' }}
        onChange={vi.fn()} onFetched={vi.fn()} />
    )
    expect(screen.getByText('分时阶段')).toBeInTheDocument()
    expect(screen.queryByText('批量面板')).toBeNull()
    expect(screen.queryByText('起始日期')).toBeNull()
  })

  it('检索交易所与资产类型过滤随请求发送', async () => {
    ;(api.fuyaoSearch as any).mockResolvedValue({ items: [] })
    const searchParams = [
      { key: 'limit', label: '检索条数上限', type: 'int', default: 10, min: 1, max: 50, step: 1 },
      { key: 'exchange', label: '交易所过滤', type: 'select', default: '', options: ['', 'SH', 'SHFE'] },
      { key: 'asset_type', label: '资产类型过滤', type: 'select', default: '', options: ['', 'fund-etf', 'futures'] },
    ]
    render(
      <FuyaoCard params={params as any} searchParams={searchParams as any}
        values={{ ...baseValues, api_key: 'front-key' }} onChange={vi.fn()} onFetched={vi.fn()} />
    )
    fireEvent.change(screen.getByPlaceholderText('如：贵州茅台 / 510300 / CU2601'), { target: { value: '510300' } })
    fireEvent.change(screen.getByLabelText('交易所过滤'), { target: { value: 'SH' } })
    fireEvent.change(screen.getByLabelText('资产类型过滤'), { target: { value: 'fund-etf' } })
    fireEvent.click(screen.getByRole('button', { name: '检索标的' }))
    await waitFor(() => expect(api.fuyaoSearch).toHaveBeenCalledWith('510300', 'front-key', {
      limit: 10, exchange: 'SH', asset_type: 'fund-etf',
    }))
  })

  it('拉取结果展示多资产摘要与完整输出 JSON', async () => {
    const result = {
      ok: true, name: 'cu.csv', asset_type: 'futures', mode: 'intraday', batch: false,
      thscode: 'CU2601.SHF', thscodes: ['CU2601.SHF'], session: 'intraday', trade_date: '0',
      interval: '1d', adjust: 'forward', start: '', end: '', rows: 1,
      columns: ['date', 'open', 'high', 'low', 'close', 'volume', 'amount', 'vwap'],
      report: { ok: false, summary: '行数不足' },
    }
    ;(api.fuyaoFetch as any).mockResolvedValue(result)
    const onFetched = vi.fn()
    render(<FuyaoCard params={params as any} values={{ ...baseValues, api_key: 'front-key' }}
      onChange={vi.fn()} onFetched={onFetched} />)
    fireEvent.click(screen.getByText('拉取并保存'))
    await waitFor(() => expect(screen.getByText('fuyao 行情完整输出 JSON')).toBeInTheDocument())
    expect(screen.getByText('futures')).toBeInTheDocument()
    expect(screen.getByText('分时')).toBeInTheDocument()
    expect(screen.getByText(/行数 1/)).toBeInTheDocument()
    expect(screen.getByText(/阶段 intraday/)).toBeInTheDocument()
    expect(onFetched).toHaveBeenCalledWith(result)
  })
})

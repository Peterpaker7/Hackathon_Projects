import {
  CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'

interface ChartMetric {
  time: string
  cpu_percent: number | null
  memory_mb: number | null
  p95_latency_ms: number | null
}

export default function MetricsHistoryChart({ data }: { data: ChartMetric[] }) {
  return <div className="chart-wrap"><ResponsiveContainer width="100%" height="100%">
    <LineChart data={data} margin={{ top: 16, right: 20, bottom: 4, left: 0 }}>
      <CartesianGrid stroke="#e2e8e4" strokeDasharray="3 3" />
      <XAxis dataKey="time" tick={{ fill: '#64748b', fontSize: 10.5 }} minTickGap={30} />
      <YAxis yAxisId="left" tick={{ fill: '#64748b', fontSize: 10.5 }} />
      <YAxis yAxisId="right" orientation="right" tick={{ fill: '#64748b', fontSize: 10.5 }} />
      <Tooltip contentStyle={{ background: '#ffffff', border: '1px solid #dfe7e2', borderRadius: 8, boxShadow: '0 8px 20px rgba(15, 23, 42, 0.08)' }} labelStyle={{ color: '#0f172a', fontWeight: 600 }} />
      <Line yAxisId="left" type="monotone" dataKey="cpu_percent" name="CPU %" stroke="#059669" strokeWidth={2} dot={false} connectNulls />
      <Line yAxisId="right" type="monotone" dataKey="memory_mb" name="Memory MB" stroke="#0d9488" strokeWidth={2} dot={false} connectNulls />
      <Line yAxisId="right" type="monotone" dataKey="p95_latency_ms" name="P95 latency ms" stroke="#d97706" strokeWidth={2} dot={false} connectNulls />
    </LineChart>
  </ResponsiveContainer></div>
}

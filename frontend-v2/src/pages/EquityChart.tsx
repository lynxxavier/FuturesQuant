import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { FuturesRun } from '@/services/api';

export default function EquityChart({ points, gm }: { points: FuturesRun['equity']; gm: boolean }) {
  return (
    <div role="img" aria-label="期货权益曲线" className="wb-subcard h-[280px] min-w-0 overflow-hidden p-3">
      <ResponsiveContainer width="100%" height="100%"><LineChart data={points}>
        <CartesianGrid stroke="hsl(var(--border))" strokeDasharray="3 3" vertical={false} />
        <XAxis dataKey="trade_date" stroke="hsl(var(--muted-foreground))" tick={{ fontSize: 11 }} tickFormatter={value => String(value).slice(0, 10)} minTickGap={18} axisLine={false} tickLine={false} />
        <YAxis width={67} stroke="hsl(var(--muted-foreground))" tick={{ fontSize: 11 }} domain={['auto', 'auto']} tickFormatter={value => Number(value).toFixed(5)} axisLine={false} tickLine={false} />
        <Tooltip
          contentStyle={{ backgroundColor: 'hsl(var(--background))', borderColor: 'hsl(var(--border))', borderRadius: '0.75rem', color: 'hsl(var(--foreground))', fontSize: 12 }}
          labelFormatter={value => String(value).slice(0, 10)}
          formatter={value => Number(value).toFixed(5)}
        />
        <Legend wrapperStyle={{ fontSize: 12 }} />
        <Line type="linear" dataKey="net_nav" name="扣费后净值" stroke="#2563eb" strokeWidth={2} dot={false} />
        {!gm && <Line type="linear" dataKey="gross_nav" name="毛净值" stroke="#10b981" strokeWidth={2} dot={false} />}
        {!gm && <Line type="linear" dataKey="benchmark_nav" name="现金基准" stroke="#71717a" strokeDasharray="5 5" dot={false} />}
      </LineChart></ResponsiveContainer>
    </div>
  );
}

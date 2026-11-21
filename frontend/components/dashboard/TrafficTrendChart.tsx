'use client';

import React from 'react';
import {
  LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, Legend,
} from 'recharts';
import type { TrafficHistoryPoint } from '@/lib/mock-data';

/** Multi-line 24h trend: Down / Up / Total. Replaces the IDS/IPS panel
 *  from the reference image with live JOGO-MON telemetry. */
export function TrafficTrendChart({ data }: { data: TrafficHistoryPoint[] }) {
  return (
    <div className="chart-card p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="section-title">Tren Trafik &amp; ONU 24 Jam</h3>
          <p className="section-subtitle">Down / Up / Total — multi-line</p>
        </div>
      </div>
      <div className="chart-plot mt-3 h-52">
        <div className="relative z-10 h-full">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: -12 }}>
              <CartesianGrid strokeDasharray="2 6" stroke="rgba(148,163,184,0.08)" vertical={false} />
              <XAxis dataKey="time" tick={{ fill: '#8b949e', fontSize: 10, fontFamily: 'var(--font-jetbrains)' }} axisLine={{ stroke: 'rgba(87,172,191,0.18)' }} tickLine={false} interval={3} />
              <YAxis tick={{ fill: '#8b949e', fontSize: 10, fontFamily: 'var(--font-jetbrains)' }} axisLine={false} tickLine={false} unit=" G" domain={[0, 'auto']} />
              <Tooltip
                contentStyle={{ background: 'rgba(2,2,2,0.94)', border: '1px solid rgba(87,172,191,0.35)', borderRadius: '0.5rem', backdropFilter: 'blur(10px)' }}
                labelStyle={{ color: '#57ACBF', fontFamily: 'var(--font-jetbrains)', fontSize: '0.6875rem' }}
                itemStyle={{ color: '#d4e4fa', fontFamily: 'var(--font-jetbrains)', fontSize: '0.75rem' }}
                formatter={(v) => `${Number(v).toFixed(2)} Gbps`}
              />
              <Legend wrapperStyle={{ fontFamily: 'var(--font-jetbrains)', fontSize: '0.6875rem' }} />
              <Line type="monotone" dataKey="traffic_in_gbps" name="Down" stroke="#57ACBF" strokeWidth={2} dot={false} />
              <Line type="monotone" dataKey="traffic_out_gbps" name="Up" stroke="#A3D0D8" strokeWidth={2} dot={false} />
              <Line type="monotone" dataKey="total_gbps" name="Total" stroke="#eef4f6" strokeWidth={1.5} strokeDasharray="4 3" dot={false} />
            </LineChart>
          </ResponsiveContainer>
        </div>
      </div>
    </div>
  );
}

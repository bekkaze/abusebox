import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid } from 'recharts';
import axios from 'axios';
import { SkeletonLine } from '../../shared/Skeleton';
import { axisStroke, axisTick, formatMoment, gridStroke, tickFormatterFor, tooltipStyle } from '../../shared/chart';

export default function HistoryChart({ hostnameId, hostname, showHostname = true }) {
  const [data, setData] = useState([]);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let active = true;
    setLoading(true);
    axios.get(`/api/hostname/${hostnameId}/history/?limit=60`)
      .then((response) => {
        if (!active) return;
        setFailed(false);
        setData((response.data.history || []).map((h) => ({
          date: h.date,
          detected: h.detected_count,
          total: h.total_providers,
        })));
      })
      .catch(() => active && setFailed(true))
      .finally(() => active && setLoading(false));
    return () => { active = false; };
  }, [hostnameId]);

  const latest = data[data.length - 1];
  const peak = data.reduce((max, point) => Math.max(max, point.detected || 0), 0);
  const summary = latest
    ? `${data.length} checks. Latest: listed on ${latest.detected} of ${latest.total} providers. Peak: ${peak}.`
    : '';

  return (
    <figure>
      <figcaption className="flex items-baseline justify-between gap-3 mb-2">
        {showHostname && <Link to={`/dashboard/assets/${hostnameId}`} title={hostname} className="font-mono text-sm font-semibold text-ink hover:text-accent truncate">{hostname}</Link>}
        {data.length > 1 && <span className="text-xs text-ink-2 whitespace-nowrap">Lists per check, last {data.length}</span>}
      </figcaption>

      {loading ? (
        <div className="h-[160px] flex items-end gap-2 px-2" aria-busy="true" aria-label="Loading chart">
          {[40, 70, 30, 55, 20, 65, 45].map((h, i) => <SkeletonLine key={i} className="flex-1" style={{ height: `${h}%` }} />)}
        </div>
      ) : failed ? (
        <p className="h-[160px] flex items-center text-sm text-s5">Could not load history.</p>
      ) : data.length === 1 ? (
        // One check is a fact, not a trend: say it instead of drawing a single bar.
        <p className="text-sm">
          <span className="font-mono text-xs text-ink-2">First-Check:</span>{' '}
          <span className="text-ink">{new Date(latest.date).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}, <span className="whitespace-nowrap">listed on {latest.detected} of {latest.total}</span></span>
        </p>
      ) : data.length === 0 ? (
        <p className="h-[160px] flex items-center text-sm text-ink-2">
          No checks yet. History appears after the first check runs.
        </p>
      ) : (
        <>
          <p className="sr-only">{summary}</p>
          <div aria-hidden="true">
            <ResponsiveContainer width="100%" height={160}>
              <BarChart data={data} margin={{ top: 4, right: 4, bottom: 0, left: -20 }}>
                <CartesianGrid vertical={false} stroke={gridStroke} />
                <XAxis dataKey="date" tickFormatter={tickFormatterFor(data.map((point) => new Date(point.date).getTime()))} tick={axisTick} stroke={axisStroke} tickLine={false} minTickGap={24} />
                <YAxis allowDecimals={false} tick={axisTick} stroke={axisStroke} tickLine={false} axisLine={false} />
                <Tooltip
                  labelFormatter={formatMoment}
                  formatter={(value, _name, item) => [`${value} of ${item.payload.total}`, 'Listed on']}
                  cursor={{ fill: 'rgb(var(--ink) / 0.06)' }}
                  contentStyle={tooltipStyle}
                />
                <Bar dataKey="detected" name="Listed on" fill="rgb(var(--s5))" radius={[2, 2, 0, 0]} maxBarSize={18} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </>
      )}
    </figure>
  );
}

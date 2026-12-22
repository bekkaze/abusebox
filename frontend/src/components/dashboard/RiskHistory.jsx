import { useEffect, useState } from 'react';
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { SkeletonLine } from '../shared/Skeleton';
import { axisStroke, axisTick, formatDay, formatMoment, gridStroke, tickFormatterFor, tooltipStyle } from '../shared/chart';
import HostnameService from '../../services/hostname';

const SHOWN_MOVES = 5;
const HEIGHT = 180;

/** Numbered on the chart, explained in the list under it: a label long enough
    to say why would sit on top of the line it explains. */
function MoveDot({ cx, cy, payload, numbers }) {
  const number = numbers.get(payload?.check_id);
  if (cx == null || cy == null) return null;
  if (!number) {
    // A score with no answered check on either side has no line to be part of.
    return payload.alone ? <circle cx={cx} cy={cy} r={2} fill="rgb(var(--accent))" /> : null;
  }
  return (
    <g>
      <circle cx={cx} cy={cy} r={9} fill="rgb(var(--accent))" stroke="rgb(var(--paper))" strokeWidth={2} />
      <text x={cx} y={cy} dy="0.35em" textAnchor="middle" fontSize={10} fontWeight={600} fill="rgb(var(--accent-ink))">{number}</text>
    </g>
  );
}

function PointTooltip({ active, payload, reasons }) {
  const point = payload?.[0]?.payload;
  if (!active || !point) return null;
  return (
    <div style={{ ...tooltipStyle, padding: '6px 10px' }}>
      <p className="text-ink-2">{formatMoment(point.time)}</p>
      <p className="mt-0.5"><span className="font-semibold tabular-nums">{point.score}</span> of 100</p>
      {reasons.has(point.check_id) && <p className="mt-0.5">{reasons.get(point.check_id)}</p>}
    </div>
  );
}

/** An asset's score at each stored check, with what moved it. */
export default function RiskHistory({ hostnameId, refreshKey }) {
  const [data, setData] = useState(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let active = true;
    HostnameService().getRiskHistory(hostnameId)
      .then((result) => { if (active) { setData(result); setFailed(false); } })
      .catch(() => active && setFailed(true));
    return () => { active = false; };
  }, [hostnameId, refreshKey]);

  if (failed) return <p className="text-sm text-s5">Could not load the score history.</p>;
  if (!data) return <SkeletonLine className="h-[180px]" />;

  const raw = data.points.map((point) => ({ ...point, time: new Date(point.date).getTime() }));
  const points = raw.map((point, index) => ({
    ...point,
    alone: point.score != null && raw[index - 1]?.score == null && raw[index + 1]?.score == null,
  }));
  const scored = points.filter((point) => point.score != null);
  const gaps = points.length - scored.length;
  const moves = data.moves.slice(-SHOWN_MOVES);
  const numbers = new Map(moves.map((move, index) => [move.check_id, index + 1]));
  const reasons = new Map(data.moves.map((move) => [move.check_id, move.reason]));

  if (scored.length < 2) {
    return <p className="text-sm text-ink-2">The score is drawn here once two checks have a result.</p>;
  }
  const first = scored[0];
  const latest = scored[scored.length - 1];

  return (
    <figure>
      <figcaption className="mb-2 flex flex-wrap items-baseline justify-between gap-x-3">
        <span className="text-sm font-medium text-ink">Score over time</span>
        <span className="text-xs text-ink-2">Last {points.length} checks, scored with model {data.model}</span>
      </figcaption>
      <p className="sr-only">
        {`Score ${first.score} on ${formatDay(first.time)}, ${latest.score} on ${formatDay(latest.time)}. ${data.moves.length ? `${data.moves.length} moves of 10 points or more, the latest listed below.` : 'No move of 10 points or more.'}`}
      </p>
      <div aria-hidden="true">
        <ResponsiveContainer width="100%" height={HEIGHT}>
          <LineChart data={points} margin={{ top: 12, right: 12, bottom: 0, left: -20 }}>
            <CartesianGrid vertical={false} stroke={gridStroke} />
            <XAxis
              dataKey="time" type="number" scale="time" domain={['dataMin', 'dataMax']}
              tickFormatter={tickFormatterFor(points.map((point) => point.time))}
              tick={axisTick} stroke={axisStroke} tickLine={false} minTickGap={32}
            />
            <YAxis domain={[0, 100]} ticks={[0, 25, 50, 75, 100]} tick={axisTick} tickLine={false} axisLine={false} />
            <Tooltip content={<PointTooltip reasons={reasons} />} cursor={{ stroke: axisStroke }} />
            {/* Steps, because a score holds until a check changes it. A check
                whose blacklists did not answer leaves a gap, not a guess. */}
            <Line
              type="stepAfter" dataKey="score" stroke="rgb(var(--accent))" strokeWidth={2} isAnimationActive={false}
              dot={(props) => <MoveDot key={props.payload.check_id} {...props} numbers={numbers} />}
              activeDot={{ r: 4, fill: 'rgb(var(--accent))', stroke: 'rgb(var(--paper))', strokeWidth: 2 }}
            />
          </LineChart>
        </ResponsiveContainer>
      </div>

      {moves.length > 0 && (
        <ol className="mt-3 space-y-1.5 text-sm">
          {moves.map((move, index) => (
            <li key={move.check_id} className="flex items-baseline gap-2">
              <span className="inline-flex h-4 w-4 flex-shrink-0 translate-y-0.5 items-center justify-center self-start rounded-full bg-accent text-2xs font-semibold text-accent-ink">{index + 1}</span>
              <span className="min-w-0">
                <span className="tabular-nums text-ink whitespace-nowrap">{move.from} → {move.to}</span>{' '}
                <span className="text-ink">{move.reason}</span>{' '}
                <span className="whitespace-nowrap text-xs text-ink-2">{formatDay(move.date)}</span>
              </span>
            </li>
          ))}
        </ol>
      )}
      {(gaps > 0 || data.moves.length > moves.length) && (
        <p className="mt-2 text-xs text-ink-2">
          {data.moves.length > moves.length && `The latest ${moves.length} of ${data.moves.length} moves. `}
          {gaps > 0 && `${gaps} check${gaps === 1 ? '' : 's'} got no usable answer from the blacklists and ${gaps === 1 ? 'is' : 'are'} left as a gap.`}
        </p>
      )}
    </figure>
  );
}

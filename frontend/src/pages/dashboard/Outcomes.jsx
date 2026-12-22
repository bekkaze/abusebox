import { useEffect, useId, useState } from 'react';
import { Link } from 'react-router-dom';
import { toast } from 'react-toastify';
import { Bar, BarChart, CartesianGrid, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { HiOutlineArrowDownTray, HiOutlineChartBar } from 'react-icons/hi2';
import { SkeletonLine } from '../../components/shared/Skeleton';
import { axisStroke, axisTick, formatDay, gridStroke, tooltipStyle } from '../../components/shared/chart';
import {
  Alert, EmptyState, Field, Fields, PageHeader, Section, inputClass, primaryButtonClass, secondaryButtonClass,
} from '../../components/shared/ui';
import { downloadOutcomes, getOutcomes } from '../../services/outcomes';

const PERIODS = [
  { key: '30', label: '30 days' },
  { key: '90', label: '90 days' },
  { key: '180', label: '6 months' },
  { key: '365', label: '1 year' },
  { key: 'dates', label: 'Dates' },
];

const th = 'px-3 py-2 font-mono text-xs font-normal text-ink-2 border-b border-rule-strong whitespace-nowrap';

/** Hours as a person would say them. Days once it is more than two. */
function duration(hours) {
  if (hours == null) return '—';
  if (hours < 1) return 'under 1 h';
  if (hours < 48) return `${Math.round(hours)} h`;
  const days = hours / 24;
  return `${days < 10 ? days.toFixed(1).replace(/\.0$/, '') : Math.round(days)} days`;
}

const fullDay = (iso) => new Date(iso).toLocaleDateString(undefined, { dateStyle: 'medium' });

/** A count and not a percentage: "0%" of one removal would read as a verdict. */
const heldOf = ({ held, relisted }) => (held + relisted ? `${held} of ${held + relisted}` : '—');

function Figure({ label, value, before, note }) {
  return (
    <div className="min-w-0">
      <p className="font-mono text-xs text-ink-2">{label}</p>
      <p className="mt-1 text-2xl font-semibold tracking-tight text-ink">{value}</p>
      <p className="mt-0.5 text-xs text-ink-2">{before == null ? note : before === '—' ? 'No figure for the period before' : `${before} in the period before`}</p>
    </div>
  );
}

function OverTimeTooltip({ active, payload, weekly }) {
  const bucket = payload?.[0]?.payload;
  if (!active || !bucket) return null;
  return (
    <div style={{ ...tooltipStyle, padding: '6px 10px' }}>
      <p className="text-ink-2">{weekly ? `Week from ${formatDay(bucket.start)}` : formatDay(bucket.start)}</p>
      <p className="mt-0.5 tabular-nums">{bucket.fresh} new</p>
      <p className="tabular-nums">{bucket.cleared} cleared</p>
    </div>
  );
}

function OverTime({ buckets }) {
  const weekly = buckets.length > 1 && new Date(buckets[1].start) - new Date(buckets[0].start) > 2 * 86400000;
  // Cleared is drawn below the line, so which is which never rests on colour.
  const data = buckets.map((bucket) => ({ start: bucket.start, fresh: bucket.new, cleared: bucket.cleared, below: -bucket.cleared }));
  const fresh = data.reduce((sum, bucket) => sum + bucket.fresh, 0);
  const cleared = data.reduce((sum, bucket) => sum + bucket.cleared, 0);
  if (!fresh && !cleared) return <p className="text-sm text-ink-2">No listing appeared or cleared in this period.</p>;
  return (
    <figure>
      <figcaption className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-2">
        <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm bg-s5" aria-hidden="true" /> New, above the line</span>
        <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm bg-accent" aria-hidden="true" /> Cleared, below it</span>
        <span>Per {weekly ? 'week' : 'day'}</span>
      </figcaption>
      <p className="sr-only">{`${fresh} new listings and ${cleared} cleared over ${data.length} ${weekly ? 'weeks' : 'days'}.`}</p>
      <div aria-hidden="true">
        <ResponsiveContainer width="100%" height={200}>
          <BarChart data={data} stackOffset="sign" margin={{ top: 4, right: 4, bottom: 0, left: -20 }}>
            <CartesianGrid vertical={false} stroke={gridStroke} />
            <XAxis dataKey="start" tickFormatter={formatDay} tick={axisTick} stroke={axisStroke} tickLine={false} axisLine={false} minTickGap={32} />
            <YAxis allowDecimals={false} tickFormatter={Math.abs} tick={axisTick} tickLine={false} axisLine={false} />
            <Tooltip content={<OverTimeTooltip weekly={weekly} />} cursor={{ fill: 'rgb(var(--ink) / 0.06)' }} />
            <Bar dataKey="fresh" stackId="listings" fill="rgb(var(--s5))" radius={[2, 2, 0, 0]} maxBarSize={18} isAnimationActive={false} />
            <Bar dataKey="below" stackId="listings" fill="rgb(var(--accent))" radius={[2, 2, 0, 0]} maxBarSize={18} isAnimationActive={false} />
            <ReferenceLine y={0} stroke={axisStroke} />
          </BarChart>
        </ResponsiveContainer>
      </div>
    </figure>
  );
}

function ByList({ rows }) {
  if (!rows.length) return <p className="text-sm text-ink-2">No list had your assets on it in this period.</p>;
  return (
    <div className="table-wrap relative overflow-x-auto">
      <table className="w-full border-collapse text-sm">
        <caption className="sr-only">Listings by blacklist</caption>
        <thead className="bg-sunk">
          <tr className="text-left">
            <th scope="col" className={th}>List</th>
            <th scope="col" className={`${th} text-right`}>New</th>
            <th scope="col" className={`${th} text-right`}>Cleared</th>
            <th scope="col" className={`${th} text-right`}>Still listed</th>
            <th scope="col" className={`${th} text-right`}>Median time</th>
            <th scope="col" className={`${th} text-right`}>Came back</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.provider} className="border-b border-rule last:border-b-0">
              <th scope="row" className="px-3 py-2 text-left font-normal text-ink" title={row.provider}>{row.name}</th>
              <td className="px-3 py-2 text-right tabular-nums">{row.new}</td>
              <td className="px-3 py-2 text-right tabular-nums">{row.cleared}</td>
              <td className="px-3 py-2 text-right tabular-nums">{row.still_listed}</td>
              <td className="px-3 py-2 text-right tabular-nums whitespace-nowrap">{duration(row.median_hours_listed)}</td>
              <td className="px-3 py-2 text-right tabular-nums">{row.relisted}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ByCause({ rows }) {
  if (!rows.length) return <p className="text-sm text-ink-2">No new listings in this period.</p>;
  const most = Math.max(...rows.map((row) => row.new));
  return (
    <ul className="space-y-2.5">
      {rows.map((row) => (
        <li key={row.cause}>
          <div className="flex items-baseline justify-between gap-3 text-sm">
            <span className="text-ink">{row.label}</span>
            <span className="tabular-nums text-ink">{row.new}</span>
          </div>
          <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-sunk" aria-hidden="true">
            <div className="h-full rounded-full bg-accent" style={{ width: `${(100 * row.new) / most}%` }} />
          </div>
        </li>
      ))}
    </ul>
  );
}

/** What the numbers cover, said before they are read. */
function Coverage({ data }) {
  const { complete, previous_complete: previousComplete, data_from: from, retention_days: retention } = data.coverage;
  if (complete && previousComplete) return null;
  const why = retention > 0 ? `History is kept for ${retention} days, so it starts on ${fullDay(from)}.` : `Your first asset was added on ${fullDay(from)}.`;
  return (
    <Alert tone="info">
      {why}{' '}
      {complete
        ? 'The period before is only partly covered, so the comparison is not like for like.'
        : 'This period is only partly covered, and the one before it has less or nothing.'}
      {retention > 0 && <> You can keep more under <Link to="/dashboard/settings?tab=retention" className="font-semibold underline">Data retention</Link>.</>}
    </Alert>
  );
}

function Report({ data }) {
  const { current, previous } = data;
  const removals = current.removals;
  return (
    <div className="space-y-6">
      <Coverage data={data} />

      <div className="panel grid grid-cols-2 gap-x-8 gap-y-6 p-5 lg:grid-cols-4">
        <Figure label="New-Listings" value={current.new_listings} before={previous.new_listings} />
        <Figure label="Median-Time-Listed" value={duration(current.median_hours_listed)} before={duration(previous.median_hours_listed)} />
        <Figure label="Removals-Held" value={heldOf(removals)} before={heldOf(previous.removals)} />
        <Figure
          label="Still-Listed" value={current.still_listed}
          note={`on ${current.assets_affected} of ${data.assets.total} assets listed at some point`}
        />
      </div>

      <Section title="New and cleared"><OverTime buckets={data.over_time} /></Section>

      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <Section title="By list" className="min-w-0"><ByList rows={data.by_list} /></Section>
        <div className="space-y-6">
          <Section title="Why they were listed"><ByCause rows={data.by_cause} /></Section>
          <Section title="Removal requests">
            <Fields>
              <Field name="Requested">
                <span className="tabular-nums">{removals.requested}</span>
                {removals.requested_against_advice > 0 && <span className="text-ink-2">, {removals.requested_against_advice} before the cause was fixed</span>}
              </Field>
              <Field name="Cleared"><span className="tabular-nums">{removals.cleared}</span></Field>
              <Field name="Median-Wait">{duration(removals.median_hours_to_clear)}</Field>
              <Field name="Held"><span className="tabular-nums">{removals.held}</span></Field>
              <Field name="Came-Back"><span className="tabular-nums">{removals.relisted}</span></Field>
              {removals.not_known > 0 && <Field name="Not-Known"><span className="tabular-nums">{removals.not_known}</span></Field>}
            </Fields>
            <p className="mt-3 text-xs text-ink-2">
              Held means the list was asked again 30 days after it removed the asset, and it was still clear.
              {removals.not_known > 0 && ' Not known means nothing has checked since, or the list has not answered.'}
            </p>
          </Section>
        </div>
      </div>

      <p className="max-w-prose text-xs text-ink-2">
        A listing is seen at the check that finds it, so times are only as fine as your check interval. Listings already
        there when an asset was added are counted but not timed. Deleting an asset deletes its history from these totals.
      </p>
    </div>
  );
}

export default function Outcomes() {
  const id = useId();
  const [period, setPeriod] = useState('30');
  const [dates, setDates] = useState({ start: '', end: '' });
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);

  const custom = period === 'dates';
  const params = custom ? { start: dates.start, ...(dates.end ? { end: dates.end } : {}) } : { days: Number(period) };
  const ready = !custom || Boolean(dates.start);
  const query = JSON.stringify(params);

  useEffect(() => {
    if (!ready) return undefined;
    let active = true;
    setLoading(true);
    getOutcomes(JSON.parse(query))
      .then((result) => { if (active) { setData(result); setError(''); } })
      .catch((err) => active && setError(typeof err.response?.data?.detail === 'string' ? err.response.data.detail : 'Could not load outcomes. Check your connection and try again.'))
      .finally(() => active && setLoading(false));
    return () => { active = false; };
  }, [query, ready]);

  const save = (format) => downloadOutcomes(params, format).catch(() => toast.error('Could not create the file. Try again.'));
  const canSave = ready && data && !error && data.assets.total > 0;

  if (data && data.assets.total === 0) {
    return (
      <EmptyState icon={HiOutlineChartBar} title="Nothing to report on yet" action={<Link to="/dashboard/assets" className={primaryButtonClass}>Add an asset</Link>}>
        Once your assets are being checked, this page counts the listings that appear, how long they last, and whether removals hold.
      </EmptyState>
    );
  }

  return (
    <section>
      <PageHeader
        title="Outcomes"
        description="Listings that appeared and cleared, how long they lasted, and whether removals held, next to the period before."
        actions={(
          <>
            <button type="button" className={secondaryButtonClass} disabled={!canSave} onClick={() => save('csv')}><HiOutlineArrowDownTray aria-hidden="true" /> CSV</button>
            <button type="button" className={secondaryButtonClass} disabled={!canSave} onClick={() => save('json')}><HiOutlineArrowDownTray aria-hidden="true" /> JSON</button>
          </>
        )}
      />
      <p className="mt-1 text-xs text-ink-2">The files hold these totals only: no hostname or address, and AbuseBox sends them nowhere.</p>

      <div className="mt-4 flex flex-wrap items-end gap-x-4 gap-y-3">
        <div role="group" aria-label="Period" className="flex flex-wrap gap-1">
          {PERIODS.map((option) => (
            <button
              key={option.key}
              type="button"
              aria-pressed={period === option.key}
              onClick={() => setPeriod(option.key)}
              className={`inline-flex h-8 items-center rounded-md px-3 text-sm transition-colors ${
                period === option.key
                  ? 'bg-accent-soft text-accent font-semibold ring-1 ring-inset ring-accent/30'
                  : 'text-ink-2 font-medium hover:text-ink hover:bg-sunk'
              }`}
            >
              {option.label}
            </button>
          ))}
        </div>
        {custom && (
          <div className="flex flex-wrap items-center gap-2 text-sm text-ink-2">
            <label htmlFor={`${id}-start`}>From</label>
            <input id={`${id}-start`} type="date" value={dates.start} onChange={(e) => setDates((d) => ({ ...d, start: e.target.value }))} className={`${inputClass.replace('w-full', '')} w-40`} />
            <label htmlFor={`${id}-end`}>to</label>
            <input id={`${id}-end`} type="date" value={dates.end} onChange={(e) => setDates((d) => ({ ...d, end: e.target.value }))} className={`${inputClass.replace('w-full', '')} w-40`} />
          </div>
        )}
      </div>

      <div className={`mt-5 transition-opacity ${loading && data ? 'opacity-60' : ''}`} aria-busy={loading}>
        {error ? (
          <Alert tone="error">{error}</Alert>
        ) : !ready ? (
          <p className="text-sm text-ink-2">Choose the first day of the period.</p>
        ) : !data ? (
          <div className="space-y-4" aria-label="Loading outcomes">
            <SkeletonLine className="h-24" /><SkeletonLine className="h-56" /><SkeletonLine className="h-40" />
          </div>
        ) : (
          <Report data={data} />
        )}
      </div>
    </section>
  );
}

// What every recharts chart here shares: tokens for ink and rules, and the
// tooltip drawn as a small panel. SVG attributes cannot take Tailwind classes.

export const axisTick = { fontSize: 11, fill: 'rgb(var(--ink-2))', fontFamily: 'Commit Mono, monospace' };
export const axisStroke = 'rgb(var(--rule-strong))';
export const gridStroke = 'rgb(var(--rule))';

export const tooltipStyle = {
  borderRadius: '6px',
  fontSize: '12px',
  border: '1px solid rgb(var(--rule))',
  background: 'rgb(var(--paper))',
  color: 'rgb(var(--ink))',
  boxShadow: '0 4px 12px rgb(0 0 0 / 0.08)',
};

export const formatDay = (value) => {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
};

export const formatMoment = (value) => {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
};

const formatTime = (value) => {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
};

/** Tick text for a run of times: within ~2 days the date alone repeats on
    every tick, so the time is shown instead. */
export const tickFormatterFor = (times) => {
  const known = times.filter((time) => !Number.isNaN(time));
  return known.length > 1 && Math.max(...known) - Math.min(...known) < 2 * 86400000 ? formatTime : formatDay;
};

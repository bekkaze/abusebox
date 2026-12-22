import { Link } from 'react-router-dom';
import { HiArrowSmallDown, HiArrowSmallUp } from 'react-icons/hi2';
import { Section } from '../../shared/ui';

function MoverList({ title, moves, worse }) {
  const Arrow = worse ? HiArrowSmallUp : HiArrowSmallDown;
  return (
    <div className="min-w-0">
      <h3 className="mb-1 font-mono text-xs text-ink-2">{title}</h3>
      <ul>
        {moves.map((move) => (
          <li key={move.hostname_id} className="flex items-start justify-between gap-3 border-b border-rule py-2 last:border-b-0">
            <span className="min-w-0">
              <Link to={`/dashboard/assets/${move.hostname_id}`} title={move.hostname} className="block truncate font-mono text-[13px] text-ink hover:text-accent">
                {move.hostname}
              </Link>
              <span className="block text-sm text-ink-2">{move.reason}</span>
            </span>
            <span className="flex-shrink-0 text-right">
              <span className={`inline-flex items-center text-sm font-semibold tabular-nums ${worse ? 'text-s5' : 'text-s2'}`}>
                <Arrow aria-hidden="true" />
                <span className="sr-only">{worse ? 'up' : 'down'} </span>{Math.abs(move.change)}
              </span>
              <span className="block text-xs tabular-nums text-ink-2 whitespace-nowrap">{move.from} → {move.to}</span>
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Whose risk score moved most lately, and what moved it. Nothing at all when
    nothing moved: the panel is news, not a fixture. */
export default function Movers({ movers, className = '' }) {
  const up = movers?.up || [];
  const down = movers?.down || [];
  if (!up.length && !down.length) return null;
  return (
    <Section className={className} title="Biggest movers" action={<span className="text-xs text-ink-2">Risk score, last {movers.days} days</span>}>
      <div className={`grid gap-x-10 gap-y-5 ${up.length && down.length ? 'md:grid-cols-2' : ''}`}>
        {up.length > 0 && <MoverList title="Got worse" moves={up} worse />}
        {down.length > 0 && <MoverList title="Got better" moves={down} />}
      </div>
    </Section>
  );
}

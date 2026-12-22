import { riskBand } from './riskBand';
import { roleLabel } from './roles';

/**
 * The 0-100 priority score an asset's findings add up to.
 *
 * The number is only half of it. A score you cannot take apart is a number to
 * argue with, so the badge carries the factors that produced it in its
 * tooltip, and the panel below spells them out. Both come from the backend
 * (see services/risk.py and risk2.py), which is also where the weights live.
 */

const FACTOR_LABELS = {
  blacklist: 'Blacklists',
  reachability: 'Reachability',
  certificate: 'Certificate',
  domain: 'Domain',
  email_auth: 'Email auth',
  mail_config: 'Mail setup',
  reputation: 'Reputation',
  web: 'Website',
};

const factorLabel = (name) => FACTOR_LABELS[name] || name;
const sentence = (text) => (text ? text[0].toUpperCase() + text.slice(1) : '');

/** Compact score for a row or a card. */
export function RiskBadge({ risk, className = '' }) {
  if (!risk || typeof risk.score !== 'number') return null;
  const band = riskBand(risk.score);
  const why = (risk.factors || [])
    .map((factor) => `${factorLabel(factor.factor)}: ${factor.points} of ${factor.of}${factor.detail ? ` (${factor.detail})` : ''}`)
    .join('\n');
  return (
    <span
      className={`inline-flex items-baseline gap-1.5 rounded-md px-1.5 py-0.5 text-xs font-semibold tabular-nums ${band.chip} ${className}`}
      title={why ? `Risk ${risk.score} of 100\n${why}` : `Risk ${risk.score} of 100`}
    >
      <span>{risk.score}</span>
      <span className="font-normal opacity-80">{band.label}</span>
    </span>
  );
}

/** Where an asset's role came from, in words. */
function roleSource(risk) {
  if (risk.role_source === 'set') return `${roleLabel(risk.role)}, set by you`;
  if (risk.role_source === 'seen') return `${roleLabel(risk.role)}, from what the checks saw`;
  return 'Not known, so nothing is left out. Choose one under Edit.';
}

/** Each factor that scores differently under the two models, and why. */
export function ScoreChanges({ changes, className = '' }) {
  if (!changes?.length) return null;
  return (
    <ul className={`space-y-1 ${className}`}>
      {changes.map((change) => (
        <li key={change.factor} className="text-sm text-ink-2">
          <span className="font-mono text-xs">{factorLabel(change.factor)}</span>{' '}
          <span className="tabular-nums text-ink whitespace-nowrap">{change.from} → {change.to}</span>{' '}
          <span>{sentence(change.why)}</span>
        </li>
      ))}
    </ul>
  );
}

function OtherModel({ model, compare }) {
  const other = model === 2 ? 1 : 2;
  const mine = compare[String(model)];
  const theirs = compare[String(other)];
  const title = other === 2 ? 'Risk score 2 (preview)' : 'Risk score 1';
  if (mine.score === theirs.score && !compare.changes.length) {
    return <p className="text-sm text-ink-2">{title} is the same for this asset: {theirs.score}.</p>;
  }
  return (
    <details>
      <summary className="cursor-pointer text-sm font-medium text-accent hover:underline underline-offset-2">
        {title}: <span className="tabular-nums">{theirs.score}</span>, compared with {mine.score}
      </summary>
      <p className="mt-2 text-xs text-ink-2">From score 1 to score 2:</p>
      <ScoreChanges changes={compare.changes} className="mt-1" />
    </details>
  );
}

/** The score with its working shown, for an asset's own page. */
export function RiskBreakdown({ risk, model = 1, compare }) {
  if (!risk || typeof risk.score !== 'number') return null;
  const band = riskBand(risk.score);
  const factors = risk.factors || [];
  const notScored = risk.not_scored || [];
  return (
    <div className="space-y-3">
      <p className="flex flex-wrap items-baseline gap-x-2.5">
        <span className={`font-mono text-[1.75rem] leading-none font-semibold ${band.text}`}>{risk.score}</span>
        <span className="text-sm text-ink-2">of 100 · {band.label}</span>
      </p>

      {factors.length === 0 ? (
        <p className="text-sm text-ink-2">No findings contribute to a score for this asset.</p>
      ) : (
        <ul className="space-y-1.5">
          {factors.map((factor) => (
            <li key={factor.factor} className="flex flex-wrap items-baseline gap-x-2 text-sm sm:flex-nowrap">
              <span className="w-28 flex-shrink-0 font-mono text-xs text-ink-2">{factorLabel(factor.factor)}</span>
              {/* Width is the share of that factor's own maximum, so a full bar
                  means "as bad as this factor gets" rather than "worst asset". */}
              <span className="relative h-1.5 w-20 flex-shrink-0 overflow-hidden rounded-full bg-sunk" aria-hidden="true">
                <span
                  className="absolute inset-y-0 left-0 rounded-full bg-accent"
                  style={{ width: `${Math.min(100, (factor.points / factor.of) * 100)}%` }}
                />
              </span>
              <span className="tabular-nums text-ink">{factor.points}</span>
              <span className="whitespace-nowrap text-ink-2">of {factor.of}</span>
              {factor.detail && <span className="w-full min-w-0 text-ink-2 sm:w-auto sm:flex-1">{sentence(factor.detail)}</span>}
            </li>
          ))}
        </ul>
      )}

      {model === 2 && (
        <p className="text-sm">
          <span className="font-mono text-xs text-ink-2">Role:</span> <span className="text-ink">{roleSource(risk)}</span>
        </p>
      )}
      {notScored.length > 0 && (
        <div>
          <p className="font-mono text-xs text-ink-2">Not-Scored:</p>
          <ul className="mt-1 space-y-0.5 text-sm text-ink-2">
            {notScored.map((item) => <li key={item.factor}>{sentence(item.reason)}</li>)}
          </ul>
        </div>
      )}

      {compare && <OtherModel model={model} compare={compare} />}

      <p className="text-xs text-ink-2">
        Added up from this asset&apos;s findings to rank it against the others. Not a
        probability: nothing here is calibrated against outcomes.
      </p>
    </div>
  );
}

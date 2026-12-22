import { useEffect, useId, useState } from 'react';
import { Link } from 'react-router-dom';
import { toast } from 'react-toastify';
import HostnameService from '../../../services/hostname';
import { updateRiskSettings } from '../../../services/settings';
import { riskBand } from '../../shared/riskBand';
import { ScoreChanges } from '../../shared/RiskScore';
import { roleLabel } from '../../shared/roles';
import { SkeletonLine } from '../../shared/Skeleton';
import { Alert, Section, Spinner, primaryButtonClass } from '../../shared/ui';

const MODELS = [
  {
    value: 1,
    title: 'Score 1',
    text: 'Scores every asset as a website: ports 80 and 443 and the web certificate. What AbuseBox has used since 1.4.',
  },
  {
    value: 2,
    title: 'Score 2, preview',
    text: 'Scores each asset for what it is. A mail server is judged on port 25, its mail certificate and its reverse DNS, and a listing that came back after removal counts for more. Becomes the default in 2.0.',
  },
];

const plural = (count, word) => `${count} ${word}${count === 1 ? '' : 's'}`;
const band = (score) => <span className={`font-semibold ${riskBand(score).text}`}>{score}</span>;

function Preview({ preview }) {
  const unknown = preview.roles.unknown;
  if (preview.scored === 0) return <p className="text-sm text-ink-2">No asset has been checked yet, so there is nothing to compare.</p>;
  return (
    <>
      <p className="text-sm text-ink-2">
        {preview.changed === 0
          ? `Both models give the same score for ${preview.scored === 1 ? 'your checked asset' : `all ${preview.scored} checked assets`}.`
          : `${preview.changed} of ${plural(preview.scored, 'checked asset')} would score differently.`}
        {unknown > 0 && ` The role of ${plural(unknown, 'asset')} is not known, so nothing is left out of ${unknown === 1 ? 'its' : 'their'} score. Set it under Edit.`}
      </p>
      {preview.rows.length > 0 && (
        <ul className="mt-3 table-wrap inset">
          {preview.rows.map((row) => (
            <li key={row.hostname_id} className="border-b border-rule px-3 py-2.5 last:border-b-0">
              <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-0.5">
                <Link to={`/dashboard/assets/${row.hostname_id}`} className="min-w-0 truncate font-mono text-[13px] text-ink hover:text-accent">{row.hostname}</Link>
                <span className="text-sm tabular-nums whitespace-nowrap">
                  <span className="sr-only">Score 1 </span>{band(row.score_1)} → <span className="sr-only">score 2 </span>{band(row.score_2)}
                </span>
              </div>
              <p className="text-xs text-ink-2">
                {row.role === 'unknown' ? 'Role not known' : `${roleLabel(row.role)}${row.role_source === 'set' ? '' : ', from what the checks saw'}`}
              </p>
              <ScoreChanges changes={row.changes} className="mt-1.5" />
            </li>
          ))}
        </ul>
      )}
      {preview.changed > preview.rows.length && (
        <p className="mt-2 text-xs text-ink-2">The {preview.rows.length} largest differences. Each asset&apos;s own page shows both scores.</p>
      )}
    </>
  );
}

/** Which score ranks the assets, with both scores side by side to choose from. */
export default function RiskPanel({ isAdmin }) {
  const id = useId();
  const [preview, setPreview] = useState(null);
  const [failed, setFailed] = useState(false);
  const [model, setModel] = useState(1);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    HostnameService().getRiskPreview()
      .then((data) => { setPreview(data); setModel(data.risk_model); })
      .catch(() => setFailed(true));
  }, []);

  if (failed) return <Alert tone="error" className="max-w-2xl">Could not load the risk score settings. Reload the page to try again.</Alert>;
  if (!preview) {
    return (
      <div className="max-w-2xl space-y-3" aria-busy="true" aria-label="Loading risk score settings">
        {[...Array(4)].map((_, i) => <SkeletonLine key={i} className="h-10" />)}
      </div>
    );
  }

  const save = async (event) => {
    event.preventDefault();
    setSaving(true);
    try {
      const saved = await updateRiskSettings({ risk_model: model });
      setPreview((current) => ({ ...current, risk_model: saved.risk_model }));
      toast.success(`Assets are now ranked by score ${saved.risk_model}`);
    } catch (err) {
      toast.error(err.response?.status === 403 ? 'Only admins can change this setting.' : 'Could not save the setting.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={save} className="max-w-2xl space-y-6">
      {!isAdmin && <Alert tone="info">Only admins can change this setting.</Alert>}
      <Section title="Risk score" id={`${id}-title`}>
        <fieldset disabled={!isAdmin || saving} aria-labelledby={`${id}-title`}>
          <div className="space-y-2">
            {MODELS.map((option) => (
              <label
                key={option.value}
                className={`flex items-start gap-3 rounded-md border px-3.5 py-3 ${isAdmin ? 'cursor-pointer' : ''} ${
                  model === option.value ? 'border-accent bg-accent-soft' : 'border-rule-strong hover:bg-sunk'
                }`}
              >
                <input
                  type="radio" name={`${id}-model`} value={option.value} checked={model === option.value}
                  onChange={() => setModel(option.value)} className="mt-0.5 h-4 w-4 flex-shrink-0 accent-accent"
                />
                <span className="min-w-0">
                  <span className="block text-sm font-semibold text-ink">
                    {option.title}
                    {preview.risk_model === option.value && <span className="ml-2 font-normal text-ink-2">In use</span>}
                  </span>
                  <span className="mt-0.5 block text-sm text-ink-2">{option.text}</span>
                </span>
              </label>
            ))}
          </div>
        </fieldset>
        <p className="mt-3 text-xs text-ink-2">
          Applies to everyone on this install. Alerts do not depend on it, and you can switch back at any time: past checks are scored again from their stored results.
        </p>
      </Section>

      <Section title="What would change" id={`${id}-preview`}>
        <Preview preview={preview} />
      </Section>

      {isAdmin && (
        <button type="submit" className={primaryButtonClass} disabled={saving || model === preview.risk_model}>
          {saving && <Spinner />} {saving ? 'Saving' : 'Save changes'}
        </button>
      )}
    </form>
  );
}

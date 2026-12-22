// What an asset is for. Risk score 2 reads it; the server works it out from
// the checks unless someone chooses.

export const ROLE_OPTIONS = [
  { value: '', label: 'Automatic' },
  { value: 'mail', label: 'Mail server' },
  { value: 'web', label: 'Web server' },
  { value: 'domain', label: 'Domain' },
];

export function roleLabel(role) {
  return ROLE_OPTIONS.find((option) => option.value && option.value === role)?.label || 'Not known';
}

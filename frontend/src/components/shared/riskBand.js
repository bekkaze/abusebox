// Bands are for colour only. They are not a second scale, and the number is
// always shown beside them, because "62" ranks and "High" does not.
const BANDS = [
  { from: 60, label: 'High', text: 'text-s5', chip: 'bg-s5-soft text-s5' },
  { from: 30, label: 'Elevated', text: 'text-s4', chip: 'bg-s4-soft text-s4' },
  { from: 1, label: 'Low', text: 'text-ink-2', chip: 'bg-sunk text-ink-2' },
  { from: 0, label: 'None', text: 'text-s2', chip: 'bg-s2-soft text-s2' },
];

export function riskBand(score) {
  return BANDS.find((band) => score >= band.from) || BANDS[BANDS.length - 1];
}

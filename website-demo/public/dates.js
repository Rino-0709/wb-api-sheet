export function isDateKey(value) {
  const time = new Date(`${value}T12:00:00Z`);
  return (
    /^\d{4}-\d{2}-\d{2}$/.test(value || '') &&
    Number.isFinite(time.getTime()) &&
    time.toISOString().slice(0, 10) === value
  );
}

export function shiftDate(value, days) {
  const time = new Date(`${value}T12:00:00Z`);
  time.setUTCDate(time.getUTCDate() + days);
  return time.toISOString().slice(0, 10);
}

export function calendarPeriod(input, min, max) {
  const clamp = (value, fallback) =>
    isDateKey(value) ? (value < min ? min : value > max ? max : value) : fallback;
  const [from, to] = [clamp(input?.from, min), clamp(input?.to, max)].sort();
  return {
    from,
    to,
    days: Math.round((new Date(to) - new Date(from)) / 86400000) + 1,
    label: `${from.split('-').reverse().join('.')} – ${to.split('-').reverse().join('.')}`,
  };
}

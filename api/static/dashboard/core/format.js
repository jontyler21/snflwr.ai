export function formatDuration(minutes) {
  const m = Math.max(0, Math.round(Number(minutes) || 0));
  if (m < 60) return `${m}m`;
  return `${Math.floor(m / 60)}h ${m % 60}m`;
}

export function aggregateActivity(sessions = []) {
  return sessions.reduce(
    (acc, s) => ({
      totalSessions: acc.totalSessions + 1,
      totalQuestions: acc.totalQuestions + (Number(s.questions_asked) || 0),
      totalMinutes: acc.totalMinutes + (Number(s.duration_minutes) || 0),
    }),
    { totalSessions: 0, totalQuestions: 0, totalMinutes: 0 }
  );
}

/** Minutes for each day with a session, oldest first.
 *  A day is the parent's own: an evening in the US is already tomorrow in UTC. */
export function minutesPerDay(sessions = []) {
  const byDay = new Map();
  sessions.forEach((s) => {
    const started = new Date(s.started_at || s.created_at || NaN);
    if (Number.isNaN(started.getTime())) return;
    const midnight = new Date(started.getFullYear(), started.getMonth(), started.getDate()).getTime();
    byDay.set(midnight, (byDay.get(midnight) || 0) + (Number(s.duration_minutes) || 0));
  });
  return [...byDay.entries()]
    .sort(([a], [b]) => a - b)
    .map(([midnight, minutes]) => {
      const day = new Date(midnight);
      return { label: `${day.getMonth() + 1}/${day.getDate()}`, minutes };
    });
}

/** The parts of a tutor's reply, whose **bold** words the chat page shows in bold. */
export function boldParts(text) {
  return String(text)
    .split(/\*\*([^*\n]+)\*\*/)
    .map((part, i) => ({ text: part, bold: i % 2 === 1 }))
    .filter((part) => part.text);
}

const THIS_COMPUTER = ['localhost', '127.0.0.1', '[::1]'];

/** False for an address of the server itself when the page is open on another device. */
export function opensHere(url, pageHost) {
  return !THIS_COMPUTER.includes(new URL(url).hostname) || THIS_COMPUTER.includes(pageHost);
}

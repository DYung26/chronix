/** Time, duration, and date formatting helpers for the Chronix Web UI. */

export function formatMinutes(totalMinutes: number): string {
  const mins = Math.max(0, Math.round(totalMinutes));
  if (mins < 60) return `${mins}m`;
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  return m > 0 ? `${h}h ${m}m` : `${h}h`;
}

export function formatStopwatch(totalSeconds: number): string {
  const sec = Math.max(0, Math.floor(totalSeconds));
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  const pad = (n: number) => String(n).padStart(2, "0");
  return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
}

export function formatTimeHM(iso: string, timeZone?: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  try {
    return new Intl.DateTimeFormat(undefined, {
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
      timeZone: timeZone || undefined,
    }).format(d);
  } catch {
    return d.toTimeString().slice(0, 5);
  }
}

export function formatClockHMS(date: Date, timeZone?: string): string {
  try {
    return new Intl.DateTimeFormat(undefined, {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
      timeZone: timeZone || undefined,
    }).format(date);
  } catch {
    return date.toTimeString().slice(0, 8);
  }
}

export function formatEditorialDate(
  isoOrDate: string,
  timeZone?: string
): { weekday: string; monthDay: string } {
  const isDateOnly = /^\d{4}-\d{2}-\d{2}$/.test(isoOrDate);
  const d = isDateOnly ? new Date(`${isoOrDate}T12:00:00Z`) : new Date(isoOrDate);
  if (Number.isNaN(d.getTime())) return { weekday: "Today", monthDay: isoOrDate };
  const effectiveTz = isDateOnly ? "UTC" : timeZone || undefined;
  try {
    const weekday = new Intl.DateTimeFormat(undefined, {
      weekday: "long",
      timeZone: effectiveTz,
    }).format(d);
    const monthDay = new Intl.DateTimeFormat(undefined, {
      month: "long",
      day: "numeric",
      timeZone: effectiveTz,
    }).format(d);
    return { weekday, monthDay };
  } catch {
    return { weekday: d.toDateString().split(" ")[0], monthDay: d.toDateString().slice(4, 10) };
  }
}

export function formatShortDate(isoDate: string): { dow: string; month: string; day: string } {
  const d = /^\d{4}-\d{2}-\d{2}$/.test(isoDate)
    ? new Date(`${isoDate}T12:00:00Z`)
    : new Date(isoDate);
  if (Number.isNaN(d.getTime())) return { dow: "", month: isoDate, day: "" };
  const parts = new Intl.DateTimeFormat(undefined, {
    weekday: "short",
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  }).formatToParts(d);
  const get = (type: string) => parts.find((p) => p.type === type)?.value || "";
  return { dow: get("weekday"), month: get("month"), day: get("day") };
}

export function formatDeadlineShort(iso: string | null | undefined, timeZone?: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  try {
    return new Intl.DateTimeFormat(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
      timeZone: timeZone || undefined,
    }).format(d);
  } catch {
    return iso.slice(0, 16).replace("T", " ");
  }
}

export function formatRelativeSync(iso: string | null | undefined): string {
  if (!iso) return "Never synced";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "Unknown";
  const diffSec = Math.max(0, Math.floor((Date.now() - d.getTime()) / 1000));
  if (diffSec < 15) return "Just now";
  if (diffSec < 60) return `${diffSec}s ago`;
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.floor(diffMin / 60);
  return `${diffHr}h ago`;
}

export function parseHMToMinutes(hm: string): number {
  const [hStr, mStr] = hm.split(":");
  const h = Number.parseInt(hStr || "0", 10);
  const m = Number.parseInt(mStr || "0", 10);
  return (Number.isNaN(h) ? 0 : h) * 60 + (Number.isNaN(m) ? 0 : m);
}

export function toLocalInputValue(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

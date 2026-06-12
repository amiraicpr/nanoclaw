/**
 * Late-publish detection — decide whether a script should still publish if
 * its cron fired well after the scheduled hour (e.g. Mac woke up late).
 *
 * Usage:
 *   const status = lateStatus({ scheduledHour: 9, staleAfter: 14, skipAfter: 18 });
 *   if (status === "skip")    return; // too late
 *   if (status === "late")    isLate = true; // still publish, but flag
 *   if (status === "normal")  / continue /;
 */

export type LateStatus = "early" | "normal" | "late" | "skip";

export function tashkentHour(date: Date = new Date()): number {
  return parseInt(
    new Intl.DateTimeFormat("en-US", { hour: "2-digit", hour12: false, timeZone: "Asia/Tashkent" }).format(date),
    10,
  );
}

interface CutoffOpts {
  /** Scheduled cron hour in Tashkent local time (e.g. 9 for 09:00). */
  scheduledHour: number;
  /** From this hour onward, publish is marked as late + alert (default scheduledHour+5). */
  staleAfter?: number;
  /** From this hour onward, skip publish (default scheduledHour+9). */
  skipAfter?: number;
  /** Override `now` for testing. */
  now?: Date;
}

export function lateStatus(opts: CutoffOpts): LateStatus {
  const staleAfter = opts.staleAfter ?? opts.scheduledHour + 5;
  const skipAfter  = opts.skipAfter  ?? opts.scheduledHour + 9;
  const h = tashkentHour(opts.now);
  if (h < opts.scheduledHour) return "early";
  if (h >= skipAfter && process.env.FORCE !== "1") return "skip";
  if (h >= staleAfter) return "late";
  return "normal";
}

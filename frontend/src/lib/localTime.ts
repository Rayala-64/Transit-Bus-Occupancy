/** Display the event instant in the browser's time zone, including midnight as 00:00. */
const clock = new Intl.DateTimeFormat("en-GB", {
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

export function localTime(iso: string): string {
  const instant = new Date(iso);
  return Number.isNaN(instant.getTime()) ? "—" : clock.format(instant);
}

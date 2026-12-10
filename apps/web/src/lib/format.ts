export function formatDate(iso: string): string {
  return new Date(iso).toLocaleString("en-US", { dateStyle: "medium", timeStyle: "short" });
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

export const MODE_LABEL: Record<string, string> = {
  practice: "Practice",
  authorized_live: "Authorized live",
  restricted: "Restricted (prep only)",
};

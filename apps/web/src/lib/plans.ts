/**
 * Alpha plan limits — mirror services/api/app/usage.py PLANS. These are usage
 * caps for the alpha, NOT prices. No price is shown until real costs are measured
 * (docs/BUSINESS.md).
 */
export interface PlanInfo {
  id: "free" | "pro" | "power";
  name: string;
  minutesPerMonth: number;
  tokensPerMonth: number;
  blurb: string;
}

export const PLANS: readonly PlanInfo[] = [
  {
    id: "free",
    name: "Free",
    minutesPerMonth: 30,
    tokensPerMonth: 400_000,
    blurb: "Try mock interviews and typed coaching.",
  },
  {
    id: "pro",
    name: "Pro",
    minutesPerMonth: 300,
    tokensPerMonth: 4_000_000,
    blurb: "Regular practice with resume-grounded answers.",
  },
  {
    id: "power",
    name: "Power",
    minutesPerMonth: 900,
    tokensPerMonth: 12_000_000,
    blurb: "Heavy practice and permitted live sessions.",
  },
] as const;

export const PRICE_STATUS = "Not priced yet" as const;

export function formatTokens(n: number): string {
  if (n >= 1_000_000)
    return `${(n / 1_000_000).toLocaleString("en-US", { maximumFractionDigits: 1 })}M`;
  if (n >= 1_000) return `${Math.round(n / 1_000)}k`;
  return String(n);
}

// Pure pricing + ETA helpers. The pricing microservice (services/pricing) computes quotes; the
// API uses these helpers with the seeded rate table when a call to that service fails (getQuote
// in services/quote.service.ts), and the seed script prices its demo shipments with them.
import type { ServiceLevel } from "@shipping-hub/shared";

/** Maps a destination country (ISO alpha-2) to a rate zone. Origin is Panama. */
export function resolveZoneCode(country: string): string {
  const c = country.toUpperCase();
  if (c === "PA") return "PA";
  if (c === "US") return "US";
  return "LATAM";
}

/** Volumetric weight in grams using the standard 5000 cm³/kg divisor. */
export function volumetricWeightGrams(lengthCm: number, widthCm: number, heightCm: number): number {
  return Math.round(((lengthCm * widthCm * heightCm) / 5000) * 1000);
}

export function billableWeightGrams(
  actualGrams: number,
  lengthCm: number,
  widthCm: number,
  heightCm: number,
): number {
  return Math.max(actualGrams, volumetricWeightGrams(lengthCm, widthCm, heightCm));
}

export interface RateLike {
  serviceLevel: ServiceLevel;
  baseCents: number;
  perKgCents: number;
  etaMinDays: number;
  etaMaxDays: number;
}

/** Price = base + ceil(billable kg) * perKg. Minimum one chargeable kilo. */
export function computePriceCents(rate: RateLike, billableGrams: number): number {
  const chargeableKg = Math.max(1, Math.ceil(billableGrams / 1000));
  return rate.baseCents + chargeableKg * rate.perKgCents;
}

/** Adds N business days (Mon–Fri) to a date. Skips no holidays, unlike services/pricing. */
export function addBusinessDays(start: Date, days: number): Date {
  const result = new Date(start.getTime());
  let remaining = days;
  while (remaining > 0) {
    result.setUTCDate(result.getUTCDate() + 1);
    const weekday = result.getUTCDay();
    if (weekday !== 0 && weekday !== 6) remaining -= 1;
  }
  return result;
}

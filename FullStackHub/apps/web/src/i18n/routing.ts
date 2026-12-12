import { defineRouting } from "next-intl/routing";

export const routing = defineRouting({
  locales: ["es", "en"],
  defaultLocale: "es",
  // Every page URL carries an explicit /es or /en prefix, the default locale (es) included.
  localePrefix: "always",
});

export type Locale = (typeof routing.locales)[number];

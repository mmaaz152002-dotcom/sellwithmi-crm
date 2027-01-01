const currencyLocale = (currency: string) =>
  currency === "HUF" ? "hu-HU" : currency === "USD" ? "en-US" : "en-IE";

/** Minor units are always 1/100 of the major unit (HUF: fillér, so
 *  9_765_000 minor = 97 650 Ft). HUF shows no decimals for whole forints. */
export const money = (minor: number, currency = "EUR") =>
  new Intl.NumberFormat(currencyLocale(currency), {
    style: "currency", currency,
    ...(currency === "HUF"
      ? { minimumFractionDigits: minor % 100 === 0 ? 0 : 2, maximumFractionDigits: 2 }
      : {}),
  }).format(minor / 100);

/** Signed money for ledger rows: +97 650 Ft / -12 000 Ft. */
export const signedMoney = (minor: number, currency = "EUR") =>
  new Intl.NumberFormat(currencyLocale(currency), {
    style: "currency", currency, signDisplay: "exceptZero",
    ...(currency === "HUF"
      ? { minimumFractionDigits: minor % 100 === 0 ? 0 : 2, maximumFractionDigits: 2 }
      : {}),
  }).format(minor / 100);

export const CURRENCY_OPTIONS = ["HUF", "EUR", "USD"] as const;

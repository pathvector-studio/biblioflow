import React, { createContext, useContext } from "react";
import { ja } from "../../lib/i18n/ja.ts";
import { en } from "../../lib/i18n/en.ts";
import { fmt } from "../../lib/i18n/index.tsx";

export { fmt };

const dicts = { ja, en };
const Ctx = createContext({
  locale: "en",
  t: en,
  setLocale: () => {},
});

export function I18nProvider({ locale = "en", children }) {
  return React.createElement(
    Ctx.Provider,
    { value: { locale, t: dicts[locale] ?? en, setLocale: () => {} } },
    children,
  );
}

export function useI18n() {
  return useContext(Ctx);
}

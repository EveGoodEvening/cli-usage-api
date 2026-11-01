// The page language: React context for components, and the document-level
// effects (html lang, title). The choice is stored by auth.ts (loadLang/saveLang).

import { createContext, useContext, useMemo, type ReactNode } from "react";
import type { Lang } from "../types";
import { UI, type UiText } from "./ui";

export interface I18n {
  lang: Lang;
  ui: UiText;
  /** Null outside the app root (static renders, tests): no language toggle is offered. */
  setLang: ((lang: Lang) => void) | null;
}

const DEFAULT: I18n = { lang: "zh", ui: UI.zh, setLang: null };

export const I18nContext = createContext<I18n>(DEFAULT);

export function useI18n(): I18n {
  return useContext(I18nContext);
}

export function I18nProvider({
  lang,
  setLang = null,
  children,
}: {
  lang: Lang;
  setLang?: ((lang: Lang) => void) | null;
  children?: ReactNode;
}) {
  const value = useMemo(() => ({ lang, ui: UI[lang], setLang }), [lang, setLang]);
  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export interface DocumentLike {
  documentElement: { lang: string };
  title: string;
}

/** The html lang attribute and the page title for `lang`. */
export function applyDocumentLanguage(doc: DocumentLike, lang: Lang): void {
  doc.documentElement.lang = lang === "zh" ? "zh-CN" : "en";
  doc.title = UI[lang].title;
}

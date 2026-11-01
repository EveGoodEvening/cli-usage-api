import { useEffect, useRef, type RefObject } from "react";
import type { ThemeChoice } from "../auth";
import type { Dashboard, Lang, SessionInfo } from "../types";
import { browserZone, fullLocalZoned, utcOffset } from "../format";
import { useI18n } from "../i18n";
import { ENDONYMS, UI } from "../i18n/ui";
import { Facts } from "./Facts";

function host(baseUrl: string): string {
  try {
    return new URL(baseUrl).host;
  } catch {
    return baseUrl;
  }
}

export function zoneText(now: number, lang: Lang = "zh"): string {
  return UI[lang].zoneText(browserZone(), utcOffset(now));
}

const THEMES: ThemeChoice[] = ["system", "light", "dark"];
const LANGUAGES: Lang[] = ["zh", "en"];

export function MenuPopover({
  anchor,
  onClose,
  baseUrl,
  session,
  mode,
  remembered,
  now,
  theme,
  onTheme,
  dashboard,
  onLogout,
}: {
  anchor: RefObject<HTMLButtonElement>;
  onClose: () => void;
  baseUrl: string;
  session: SessionInfo;
  mode: Dashboard["mode"];
  remembered: boolean;
  now: number;
  theme: ThemeChoice;
  onTheme: (theme: ThemeChoice) => void;
  dashboard: Dashboard | null;
  onLogout: () => void;
}) {
  const { lang, ui, setLang } = useI18n();
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const button = anchor.current;
    ref.current?.querySelector<HTMLElement>("input, button, summary")?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
      }
    };
    const onPointer = (event: MouseEvent) => {
      const target = event.target as Node;
      if (ref.current?.contains(target) || button?.contains(target)) return;
      onClose();
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onPointer);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onPointer);
      button?.focus();
    };
  }, [anchor, onClose]);

  return (
    <div className="menu" role="dialog" aria-label={ui.menu} ref={ref}>
      <section className="menu__section">
        <h2 className="kicker">{ui.appearance}</h2>
        <div className="segmented" role="radiogroup" aria-label={ui.theme}>
          {THEMES.map((value) => (
            <label key={value} className={theme === value ? "is-on" : undefined}>
              <input type="radio" name="theme" value={value} checked={theme === value} onChange={() => onTheme(value)} />
              {ui.themes[value]}
            </label>
          ))}
        </div>
      </section>
      {setLang ? (
        <section className="menu__section">
          <h2 className="kicker">{ui.languageHeading}</h2>
          <div className="segmented" role="radiogroup" aria-label={ui.languageGroup}>
            {LANGUAGES.map((value) => (
              <label key={value} className={lang === value ? "is-on" : undefined} lang={value === "zh" ? "zh-CN" : "en"}>
                <input
                  type="radio"
                  name="language"
                  value={value}
                  checked={lang === value}
                  onChange={() => setLang(value)}
                />
                {ENDONYMS[value]}
              </label>
            ))}
          </div>
        </section>
      ) : null}
      <section className="menu__section">
        <h2 className="kicker">{ui.connection}</h2>
        <Facts
          className="facts--menu"
          items={[
            { label: ui.apiAddress, value: <span title={baseUrl}>{host(baseUrl)}</span> },
            { label: ui.mode, value: mode === "demo" ? ui.modeDemo : ui.modeLive },
            { label: ui.auth, value: session.auth === "token" ? ui.authBearer : ui.authNone },
            { label: ui.tokenStorage, value: remembered ? ui.storedDevice : ui.storedTab },
            {
              label: ui.version,
              value: /^\d/.test(session.version)
                ? `v${session.version}`
                : session.version === "mock"
                  ? ui.versionDemo
                  : session.version,
            },
            { label: ui.serverTime, value: fullLocalZoned(now) },
            { label: ui.timezone, value: zoneText(now, lang) },
            { label: ui.autoRead, value: ui.autoReadValue },
          ]}
        />
        <p className="menu__note">{ui.tzNote}</p>
      </section>
      <section className="menu__section">
        <details className="raw">
          <summary>{ui.rawJson}</summary>
          <p className="menu__note">{ui.rawNote}</p>
          <pre>{dashboard ? JSON.stringify(dashboard, null, 2) : "—"}</pre>
        </details>
      </section>
      <div className="menu__foot">
        <button type="button" className="text-btn text-btn--danger" onClick={onLogout}>
          {ui.signOut}
        </button>
      </div>
    </div>
  );
}

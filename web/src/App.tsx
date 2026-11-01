import { useCallback, useEffect, useMemo, useState } from "react";
import { ApiError, createClient, type UsageClient } from "./api";
import {
  browserStorages,
  clearCredentials,
  lastBaseUrl,
  loadCredentials,
  loadLang,
  loadTheme,
  saveCredentials,
  saveLang,
  saveTheme,
  type ThemeChoice,
} from "./auth";
import type { Lang, SessionInfo } from "./types";
import { I18nProvider, applyDocumentLanguage, useI18n } from "./i18n";
import { Login, type SignedIn } from "./components/Login";
import { Shell } from "./components/Shell";
import { endsSession, signOutNotice, type SignOutNotice } from "./hooks";

interface Active {
  client: UsageClient;
  session: SessionInfo;
  remembered: boolean;
}

function systemDark(): boolean {
  try {
    return window.matchMedia("(prefers-color-scheme: dark)").matches;
  } catch {
    return false;
  }
}

function useTheme() {
  const storages = useMemo(browserStorages, []);
  const [theme, setTheme] = useState<ThemeChoice>(() => loadTheme(storages));
  const [dark, setDark] = useState(systemDark);
  useEffect(() => {
    let query: MediaQueryList;
    try {
      query = window.matchMedia("(prefers-color-scheme: dark)");
    } catch {
      return;
    }
    const onChange = () => setDark(query.matches);
    query.addEventListener("change", onChange);
    return () => query.removeEventListener("change", onChange);
  }, []);
  useEffect(() => {
    const root = document.documentElement;
    if (theme === "system") root.removeAttribute("data-theme");
    else root.setAttribute("data-theme", theme);
    saveTheme(storages, theme);
  }, [theme, storages]);
  const resolved: "light" | "dark" = theme === "system" ? (dark ? "dark" : "light") : theme;
  return { theme, setTheme, resolved };
}

/** The interface language: per browser, independent of the TUI's choice. */
function useLanguage() {
  const storages = useMemo(browserStorages, []);
  const [lang, setLang] = useState<Lang>(() => loadLang(storages));
  useEffect(() => {
    saveLang(storages, lang);
    applyDocumentLanguage(document, lang);
  }, [lang, storages]);
  return { lang, setLang };
}

export function App() {
  const { lang, setLang } = useLanguage();
  return (
    <I18nProvider lang={lang} setLang={setLang}>
      <Root />
    </I18nProvider>
  );
}

function Root() {
  const { ui } = useI18n();
  const storages = useMemo(browserStorages, []);
  const { theme, setTheme, resolved } = useTheme();
  const [active, setActive] = useState<Active | null>(null);
  const [restoring, setRestoring] = useState(true);
  const [notice, setNotice] = useState<SignOutNotice | null>(null);

  const logout = useCallback(
    (reason?: ApiError) => {
      clearCredentials(storages);
      setActive(null);
      // 401 and 429 both mean the bearer failed verification (signOutNotice
      // carries the 429 cooldown); a user-initiated sign-out has no notice.
      setNotice(signOutNotice(reason));
    },
    [storages],
  );

  // Restore a stored token once, validating it before showing any data.
  useEffect(() => {
    const loaded = loadCredentials(storages);
    if (!loaded) {
      setRestoring(false);
      return;
    }
    let cancelled = false;
    (async () => {
      try {
        const client = await createClient(loaded.credentials);
        const session = await client.session();
        if (!cancelled) setActive({ client, session, remembered: loaded.remembered });
      } catch (caught) {
        if (cancelled) return;
        if (caught instanceof ApiError && endsSession(caught)) {
          clearCredentials(storages);
          setNotice(signOutNotice(caught));
        } else {
          setNotice({ reason: caught instanceof ApiError ? caught : "unreachable", retryAt: null });
        }
      } finally {
        if (!cancelled) setRestoring(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [storages]);

  const signedIn = (result: SignedIn) => {
    saveCredentials(storages, result.credentials, result.remember);
    setNotice(null);
    setActive({ client: result.client, session: result.session, remembered: result.remember });
  };

  if (restoring) {
    return (
      <div className="login">
        <p className="empty">{ui.verifyingSaved}</p>
      </div>
    );
  }

  if (!active) {
    const initial =
      loadCredentials(storages)?.credentials.baseUrl ??
      lastBaseUrl(storages) ??
      import.meta.env.VITE_API_BASE_URL ??
      "";
    return <Login initialBaseUrl={initial} notice={notice} onSignedIn={signedIn} />;
  }

  return (
    <Shell
      key={active.client.baseUrl}
      client={active.client}
      session={active.session}
      remembered={active.remembered}
      theme={theme}
      resolvedTheme={resolved}
      onTheme={setTheme}
      onLogout={logout}
    />
  );
}

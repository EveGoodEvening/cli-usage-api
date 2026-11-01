import type { ReactNode, RefObject } from "react";
import type { AccountView, ApiMode } from "../types";
import { browserZone, relativeAge, timeTitle, utcOffset } from "../format";
import { useI18n } from "../i18n";
import { accountHealth } from "../semantics";
import { AccountsIcon, MoreIcon, RefreshIcon } from "./icons";

export function DemoBadge() {
  const { ui } = useI18n();
  return (
    <span className="badge" title={ui.demoBadgeTitle}>
      {ui.demoBadge}
      <span className="badge__more">{ui.demoBadgeMore}</span>
    </span>
  );
}

/** "● 1 异常 · ● 2 留意 · 4 个账号 · 更新于 刚刚" */
export function Status({
  views,
  receivedAt,
  clientNow,
  className,
}: {
  views: AccountView[];
  receivedAt: number | null;
  clientNow: number;
  className: string;
}) {
  const { lang, ui } = useI18n();
  let errors = 0;
  let warns = 0;
  for (const view of views) {
    const health = accountHealth(view);
    if (health === "error") errors += 1;
    else if (health === "warn") warns += 1;
  }
  const parts: ReactNode[] = [];
  if (errors) {
    parts.push(
      <span className="is-error">
        ● <span className="num">{errors}</span>
        {ui.statusErrors(errors)}
      </span>,
    );
  }
  if (warns) {
    parts.push(
      <span className="is-warn">
        ● <span className="num">{warns}</span>
        {ui.statusWarns(warns)}
      </span>,
    );
  }
  parts.push(
    <>
      <span className="num">{views.length}</span>
      {ui.statusAccounts(views.length)}
    </>,
  );
  if (receivedAt !== null) {
    parts.push(
      <>
        {ui.updated}{" "}
        <time
          dateTime={new Date(receivedAt).toISOString()}
          title={timeTitle(new Date(receivedAt).toISOString(), receivedAt, ui.prefixPageRead, lang)}
        >
          {relativeAge(receivedAt, clientNow, lang)}
        </time>
      </>,
    );
  }
  return (
    <p className={className}>
      {parts.map((part, i) => (
        <span key={i}>
          {i ? " · " : null}
          {part}
        </span>
      ))}
    </p>
  );
}

export function Header({
  mode,
  status,
  now,
  loading,
  onReload,
  menuOpen,
  onMenu,
  menuButton,
  menu,
  accountsOpen,
  onAccounts,
}: {
  mode: ApiMode;
  status: ReactNode;
  now: number;
  loading: boolean;
  onReload: () => void;
  menuOpen: boolean;
  onMenu: () => void;
  menuButton: RefObject<HTMLButtonElement>;
  menu: ReactNode;
  accountsOpen: boolean;
  onAccounts: () => void;
}) {
  const { ui } = useI18n();
  const zone = browserZone();
  const offset = utcOffset(now);
  return (
    <header className="header">
      <div className="header__inner">
        <span className="wordmark">CLIUsageAPI</span>
        {mode === "demo" ? <DemoBadge /> : null}
        <span className="header__spacer" />
        {status}
        <span
          className="header__tz num"
          title={ui.timezoneTitle(zone, offset)}
        >
          {offset}
        </span>
        <button
          type="button"
          className="icon-btn"
          onClick={onAccounts}
          aria-label={ui.manageAccounts}
          aria-pressed={accountsOpen}
          title={ui.manageAccounts}
        >
          <AccountsIcon />
        </button>
        <button
          type="button"
          className="icon-btn"
          onClick={onReload}
          disabled={loading}
          aria-label={ui.reload}
          title={ui.refresh}
        >
          <span className={loading ? "spin" : undefined}>
            <RefreshIcon />
          </span>
        </button>
        <span className="header__menu">
          <button
            type="button"
            className="icon-btn"
            ref={menuButton}
            aria-label={ui.menu}
            aria-haspopup="dialog"
            aria-expanded={menuOpen}
            onClick={onMenu}
          >
            <MoreIcon />
          </button>
          {menu}
        </span>
      </div>
    </header>
  );
}

export function DemoStrip() {
  const { ui } = useI18n();
  return (
    <div className="strip strip--demo">
      <p className="col">{ui.demoStrip}</p>
    </div>
  );
}

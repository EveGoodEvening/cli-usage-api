import { Fragment, type ReactNode } from "react";
import type { AccountView } from "../types";
import {
  UNKNOWN,
  fullLocalZoned,
  parseTime,
  relativeAge,
  relativeUntil,
  timeTitle,
} from "../format";
import { useI18n } from "../i18n";
import {
  REPEATS_STATE,
  accountHealth,
  credentialLabel,
  diagnosticLabel,
  diagnosticMessage,
  healthText,
  providerInfo,
  stateLabel,
} from "../semantics";
import { TOTAL_BALANCE_ID, accountNote, planRows } from "../view";
import { Facts, ZonedTime } from "./Facts";
import { Grants } from "./Grants";
import { MetricRow } from "./MetricRow";
import { ChevronIcon } from "./icons";

function Ago({ raw, ms, now, prefix }: { raw: string | null; ms: number; now: number; prefix: string }) {
  const { lang } = useI18n();
  return (
    <time dateTime={raw ?? undefined} title={timeTitle(raw, ms, prefix, lang)}>
      {relativeAge(ms, now, lang)}
    </time>
  );
}

/** Head meta: state, last success and last attempt kept apart, retry, freshness. */
function HeadMeta({ view, now }: { view: AccountView; now: number }) {
  const { lang, ui } = useI18n();
  const s = view.snapshot;
  if (!view.account.enabled) return <span className="group__meta">{ui.disabledNoPoll}</span>;
  if (!s) return <span className="group__meta">{ui.awaitingFirstRead}</span>;
  const health = accountHealth(view);
  const fetched = parseTime(s.fetched_at);
  const attempted = parseTime(s.attempted_at);
  const retry = parseTime(s.retry_at);
  const parts: ReactNode[] = [];
  if (s.fetch_state !== "ok") {
    parts.push(<b className={`group__state is-${health}`}>{stateLabel(s.fetch_state, lang)}</b>);
  }
  if (s.fetch_state === "ok" && fetched !== null && s.fetched_at === s.attempted_at) {
    parts.push(
      <>
        {ui.updated} <Ago raw={s.fetched_at} ms={fetched} now={now} prefix={ui.prefixLastSuccess} />
      </>,
    );
  } else {
    parts.push(
      <>
        {ui.fetched}{" "}
        {fetched === null ? ui.never : <Ago raw={s.fetched_at} ms={fetched} now={now} prefix={ui.prefixLastSuccess} />}
      </>,
    );
    parts.push(
      <>
        {ui.tried}{" "}
        {attempted === null ? (
          UNKNOWN
        ) : (
          <Ago raw={s.attempted_at} ms={attempted} now={now} prefix={ui.prefixLastAttempt} />
        )}
      </>,
    );
  }
  if (retry !== null && retry > now) {
    parts.push(
      <time
        className="is-warn"
        dateTime={s.retry_at ?? undefined}
        title={timeTitle(s.retry_at, retry, ui.prefixNextRetry, lang)}
      >
        {ui.retryIn(relativeUntil(retry, now, true, lang))}
      </time>,
    );
  }
  if (view.freshness?.last_known) parts.push(<span className="is-warn">{ui.lastKnown}</span>);
  else if (view.freshness?.stale) parts.push(<span className="is-warn">{ui.stale}</span>);
  if (view.freshness?.reset_passed) parts.push(<span className="is-warn">{ui.resetPassed}</span>);
  return (
    <span className="group__meta">
      {parts.map((part, i) => (
        <Fragment key={i}>
          {i ? " · " : null}
          <span>{part}</span>
        </Fragment>
      ))}
    </span>
  );
}

function zoned(raw: string | null | undefined, fallback: string) {
  const ms = parseTime(raw ?? null);
  return ms === null ? fallback : <ZonedTime local={fullLocalZoned(ms)} raw={raw ?? null} />;
}

function AccountFacts({ view, now, id }: { view: AccountView; now: number; id: string }) {
  const { lang, ui } = useI18n();
  const s = view.snapshot;
  const retry = parseTime(s?.retry_at ?? null);
  const kind = view.account.credential_kind;
  const diag = s?.diagnostic;
  return (
    <Facts
      className="group__facts"
      id={id}
      items={[
        { label: ui.factService, value: providerInfo(view.account.provider, lang).name },
        { label: ui.factCredential, value: kind ? credentialLabel(kind, lang) : UNKNOWN },
        { label: ui.factPollInterval, value: ui.seconds(view.account.poll_interval_seconds) },
        {
          label: ui.factStatus,
          value: `${view.account.enabled ? ui.enabled : ui.disabled} · ${healthText(view, lang)}`,
        },
        {
          label: ui.factDiagnostic,
          value: diag ? ui.diagFact(diagnosticLabel(diag.code, lang), diagnosticMessage(diag.code, lang)) : UNKNOWN,
          wide: true,
        },
        { label: ui.factLastSuccess, value: zoned(s?.fetched_at, ui.never) },
        { label: ui.factLastAttempt, value: zoned(s?.attempted_at, UNKNOWN) },
        {
          label: ui.factNextRetry,
          value:
            retry === null ? (
              ui.none
            ) : (
              <>
                <span>{ui.retryFull(fullLocalZoned(retry), relativeUntil(retry, now, true, lang))}</span>
                <span className="facts__utc">UTC {s?.retry_at}</span>
              </>
            ),
        },
        {
          label: ui.rawJson,
          wide: true,
          value: (
            <details className="raw">
              <summary>{ui.expand}</summary>
              <pre>{JSON.stringify(view, null, 2)}</pre>
            </details>
          ),
        },
      ]}
    />
  );
}

export function rowKey(accountId: string, metricId: string): string {
  return `${accountId}:${metricId}`;
}

export const GRANTS_KEY = "#grants";

const EMPTY: ReadonlySet<string> = new Set();

export function AccountGroup({
  view,
  now,
  expanded,
  onToggleRow,
  factsOpen,
  onToggleFacts,
  shared = EMPTY,
}: {
  view: AccountView;
  now: number;
  expanded: ReadonlySet<string>;
  onToggleRow: (key: string) => void;
  factsOpen: boolean;
  onToggleFacts: () => void;
  /** Notes the board already states once for several accounts. */
  shared?: ReadonlySet<string>;
}) {
  const { lang, ui } = useI18n();
  const { account, snapshot } = view;
  const health = accountHealth(view);
  const own = (note: string | null) => (note && !shared.has(note) ? note : null);
  const hoisted = own(accountNote(view, lang));
  const plan = planRows(view, lang);
  const groupNote = own(plan.groupNote);
  const muted = !!view.freshness && (view.freshness.stale || view.freshness.last_known);
  const diag = snapshot?.diagnostic ?? null;
  const diagLabel = diag ? diagnosticLabel(diag.code, lang) : null;
  const diagMessage = diag ? diagnosticMessage(diag.code, lang) : null;
  // The head already names this fetch state (by code, never by comparing prose).
  const diagRepeatsState = !!diag && !!snapshot && REPEATS_STATE.has(diag.code) && diag.code === snapshot.fetch_state;
  // A message that already opens with its label carries the label's tone instead
  // (every catalog message does, in both languages).
  const labelInMessage = !!diagMessage && !!diagLabel && diagMessage.startsWith(diagLabel);
  const mismatch = diag?.code === "balance_mismatch";
  const diagTone = `is-${mismatch ? "warn" : health === "error" ? "error" : "warn"}`;
  const factsId = `facts-${account.id}`;
  const grantsKey = rowKey(account.id, GRANTS_KEY);

  return (
    <section className={`group group--${health}`} id={`acct-${account.id}`} aria-label={account.label}>
      <header className="group__head">
        <span className={`dot dot--${health}`} role="img" aria-label={healthText(view, lang)} />
        <h2 className="group__label">{account.label}</h2>
        <span className="group__aside">
          <HeadMeta view={view} now={now} />
          <button
            type="button"
            className="group__more"
            aria-expanded={factsOpen}
            aria-controls={factsOpen ? factsId : undefined}
            onClick={onToggleFacts}
          >
            {ui.details}
            <ChevronIcon />
          </button>
        </span>
      </header>
      <p className="group__sub">
        {providerInfo(account.provider, lang).name}
        {hoisted ? ` · ${hoisted}` : null}
      </p>
      {diag ? (
        <p className="group__diag">
          {diagRepeatsState || labelInMessage ? null : <b className={diagTone}>{diagLabel}</b>}
          {diagRepeatsState || labelInMessage ? null : " — "}
          <span className={labelInMessage ? diagTone : undefined}>{diagMessage}</span>
        </p>
      ) : null}
      {groupNote ? <p className="group__note">{groupNote}</p> : null}
      {factsOpen ? <AccountFacts view={view} now={now} id={factsId} /> : null}
      {!account.enabled ? (
        <p className="group__empty">{ui.groupEmptyDisabled}</p>
      ) : !snapshot ? (
        <p className="group__empty">{ui.groupEmptyPending}</p>
      ) : (
        <ul className="rows">
          {plan.rows.map((row) => {
            const key = rowKey(account.id, row.id);
            return (
              <MetricRow
                key={row.id}
                id={row.id}
                metric={row.metric}
                now={now}
                branch={row.branch}
                muted={muted}
                detail={mismatch && row.id === TOTAL_BALANCE_ID ? row.detail : own(row.detail)}
                mismatch={mismatch && row.id === TOTAL_BALANCE_ID}
                expanded={expanded.has(key)}
                onToggle={() => onToggleRow(key)}
                factsId={`row-${account.id}-${row.id}`.replace(/[^A-Za-z0-9_-]/g, "-")}
              />
            );
          })}
          {account.provider === "claude_platform" ? (
            <Grants
              snapshot={snapshot}
              now={now}
              open={expanded.has(grantsKey)}
              onToggle={() => onToggleRow(grantsKey)}
              listId={`grants-${account.id}`}
            />
          ) : null}
        </ul>
      )}
    </section>
  );
}

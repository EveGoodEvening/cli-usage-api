import type { Grant, Snapshot } from "../types";
import { UNKNOWN, formatMoney, parseTime, relativeUntil, shortLocal, timeTitle } from "../format";
import { useI18n } from "../i18n";
import type { UiText } from "../i18n/ui";
import { grantCountLabel } from "../semantics";
import { ChevronIcon } from "./icons";

function category(ui: UiText, value: string): string {
  return (ui.grantCategories as Record<string, string>)[value] ?? value;
}

function Expiry({ grant, now }: { grant: Grant; now: number }) {
  const { lang, ui } = useI18n();
  const expiry = parseTime(grant.expires_at);
  if (expiry === null) return <span className="ink-3">{ui.expiryUnknown}</span>;
  const title = timeTitle(grant.expires_at, expiry, ui.prefixExpiry, lang);
  if (expiry <= now) {
    return (
      <time dateTime={grant.expires_at ?? undefined} title={title}>
        {ui.expiredExcluded}
      </time>
    );
  }
  return (
    <time dateTime={grant.expires_at ?? undefined} title={title}>
      {shortLocal(expiry, now, lang)} · {relativeUntil(expiry, now, false, lang)}
    </time>
  );
}

function expired(grant: Grant, now: number): boolean {
  const expiry = parseTime(grant.expires_at);
  return expiry !== null && expiry <= now;
}

/** Disclosure row and grant list for a Claude Platform account. */
export function Grants({
  snapshot,
  now,
  open,
  onToggle,
  listId,
}: {
  snapshot: Snapshot | null;
  now: number;
  open: boolean;
  onToggle: () => void;
  listId: string;
}) {
  const { ui } = useI18n();
  const grants = snapshot?.grants ?? [];
  return (
    <li className={`row row--grants${open ? " is-open" : ""}`}>
      <button type="button" className="row__hit" aria-expanded={open} aria-controls={open ? listId : undefined} onClick={onToggle}>
        <span className="row__label">{ui.grants}</span>
        <span className="row__meter" />
        <span className="row__used">
          <b className="fig">{grantCountLabel(snapshot)}</b>
        </span>
        <span className="row__rest" />
        <span className="row__reset grants__chev">
          <ChevronIcon />
        </span>
      </button>
      {open ? (
        <div className="grants" id={listId}>
          {grants.length === 0 ? (
            <p className="grants__empty">
              {snapshot?.fetch_state === "ok" ? ui.grantsNoneComplete : ui.grantsIncomplete}
            </p>
          ) : (
            <>
              <table className="grants__table">
                <thead>
                  <tr>
                    <th scope="col">{ui.grantCategory}</th>
                    <th scope="col">{ui.grantName}</th>
                    <th scope="col" className="num">
                      {ui.grantGranted}
                    </th>
                    <th scope="col" className="num">
                      {ui.grantRemaining}
                    </th>
                    <th scope="col">{ui.grantExpires}</th>
                  </tr>
                </thead>
                <tbody>
                  {grants.map((grant, i) => (
                    <tr key={grant.id ?? i} className={expired(grant, now) ? "is-expired" : undefined}>
                      <td>{category(ui, grant.category)}</td>
                      <td className="grants__name">
                        {grant.name ?? UNKNOWN}
                        {grant.program_id ? <span className="ink-3 mono"> {grant.program_id}</span> : null}
                      </td>
                      <td className="num">{formatMoney(grant.granted)}</td>
                      <td className="num">{formatMoney(grant.remaining)}</td>
                      <td>
                        <Expiry grant={grant} now={now} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <ul className="grants__cards">
                {grants.map((grant, i) => (
                  <li key={grant.id ?? i} className={expired(grant, now) ? "is-expired" : undefined}>
                    <span className="grants__name">{grant.name ?? UNKNOWN}</span>
                    <span className="num">
                      {formatMoney(grant.remaining)} / {formatMoney(grant.granted)}
                    </span>
                    <span className="grants__meta">
                      {category(ui, grant.category)} · <Expiry grant={grant} now={now} />
                    </span>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      ) : null}
    </li>
  );
}

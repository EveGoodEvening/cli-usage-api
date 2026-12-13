// Browser presentation and form rules on top of the shared server policy.
import type { CredentialKind, Lang, ProviderId, StorageClass } from "../types";
import {
  accountLimits,
  fileBasenames,
  openaiOrganizationPattern,
  pollFloors,
  prepaidKinds,
  selectableKinds,
} from "../generated/contract";
import { CREDENTIAL_LABELS, PROVIDER_ORDER, providerInfo } from "../semantics";
import { UI } from "../i18n/ui";

export function allowedKinds(provider: ProviderId): CredentialKind[] {
  // A newer server can list a provider this client cannot configure yet.
  return Object.hasOwn(selectableKinds, provider) ? [...selectableKinds[provider]] : [];
}

export function formProviders(): ProviderId[] {
  return [...PROVIDER_ORDER];
}

export function providerName(provider: ProviderId, lang: Lang = "zh"): string {
  return providerInfo(provider, lang).name;
}

export const POLL_FLOORS: Partial<Record<ProviderId, number>> = { ...pollFloors };

export function defaultInterval(provider: ProviderId): number {
  return Math.max(accountLimits.defaultInterval, POLL_FLOORS[provider] ?? 0);
}

export function defaultKind(provider: ProviderId): CredentialKind {
  return selectableKinds[provider]?.[0];
}

export function isFileKind(kind: CredentialKind | null): boolean {
  return kind !== null && Object.hasOwn(fileBasenames, kind);
}

/** Kinds that need an explicit server-side read and choice before saving. */
export function needsPrepare(kind: CredentialKind | null): kind is "grok_auth_file" | "console_session" {
  return kind === "grok_auth_file" || kind === "console_session";
}

/** Kinds whose secret travels in the save body itself. */
export function needsSecret(kind: CredentialKind | null): boolean {
  return kind === "manual_bearer" || kind === "api_key" || kind === "openai_platform_session";
}

/** The server still checks the exact login and the explicit organization choice. */
export function creditsApply(provider: ProviderId, kind: CredentialKind | null): boolean {
  return Object.hasOwn(prepaidKinds, provider) && prepaidKinds[provider].some((candidate) => candidate === kind);
}

/** zh credential labels; kindLabel() has every language. */
export const KIND_LABELS: Record<CredentialKind, string> = { ...CREDENTIAL_LABELS } as Record<CredentialKind, string>;

export function kindLabel(kind: CredentialKind, lang: Lang = "zh"): string {
  return UI[lang].credentialLabels[kind];
}

/** Local format check; the server applies the same rule (domain.openai_organization_id). */
export const OPENAI_ORGANIZATION_PATTERN = new RegExp("^" + openaiOrganizationPattern + "$");

/** zh storage labels (UI.<lang>.storageLabels has every language). */
export const STORAGE_LABELS: Record<StorageClass, string> = UI.zh.storageLabels;

/** zh default-path help (UI.<lang>.defaultPathHelp has every language). */
export const DEFAULT_PATH_HELP: Partial<Record<CredentialKind, string>> = UI.zh.defaultPathHelp;

export function referenceBasename(kind: CredentialKind): string {
  const names: Partial<Record<CredentialKind, string>> = fileBasenames;
  return names[kind] ?? "auth.json";
}

export const MIN_INTERVAL = accountLimits.minInterval;
export const MAX_INTERVAL = accountLimits.maxInterval;
export const MAX_LABEL = accountLimits.label;

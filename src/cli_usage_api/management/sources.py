"""Whitelist, parse and bind account sources without storage or network I/O."""

from __future__ import annotations

import hmac
from dataclasses import dataclass
from uuid import uuid4

from cli_usage_api.account_input import same_login
from cli_usage_api.core.policy import supports_prepaid_credits
from cli_usage_api.domain import Account, CredentialKind, ProviderId
from cli_usage_api.management import validation as validate
from cli_usage_api.management.prepared import Prepared, PrepareStore
from cli_usage_api.management.validation import OperationError

_SOURCE_KEYS = frozenset(
    {
        "credential_kind",
        "reference",
        "secret",
        "persist",
        "prepare_id",
        "choice_id",
        "organization",
    }
)
_KIND_KEYS = {
    CredentialKind.CLAUDE_CODE_FILE: frozenset({"credential_kind", "reference"}),
    CredentialKind.CODEX_AUTH_FILE: frozenset({"credential_kind", "reference"}),
    CredentialKind.GROK_AUTH_FILE: frozenset({"credential_kind", "prepare_id", "choice_id"}),
    CredentialKind.CONSOLE_SESSION: frozenset(
        {"credential_kind", "prepare_id", "choice_id", "persist"}
    ),
    CredentialKind.MANUAL_BEARER: frozenset({"credential_kind", "secret", "persist"}),
    CredentialKind.OPENAI_PLATFORM_SESSION: frozenset({"credential_kind", "secret", "persist"}),
    CredentialKind.API_KEY: frozenset({"credential_kind", "secret", "persist"}),
}
# Claude subscription read kinds may also carry the optional prepaid-credits
# organization: a prepare record and choice, or ``organization`` "none" / "keep".
_CREDITS_KEYS = frozenset({"prepare_id", "choice_id", "organization"})
_SECRET_KINDS = frozenset(
    {
        CredentialKind.MANUAL_BEARER,
        CredentialKind.OPENAI_PLATFORM_SESSION,
        CredentialKind.API_KEY,
    }
)


@dataclass(slots=True, repr=False)
class Source:
    """A validated source submission, before file checks and commit."""

    kind: CredentialKind | None
    ref: str | None
    selector: str | None = None
    organization: str | None = None
    secret: str | None = None
    persist: bool = False
    record: Prepared | None = None


class SourceParser:
    """Bind new source submissions to the right account and discovery record."""

    def __init__(self, records: PrepareStore) -> None:
        self.records = records

    def parse(
        self,
        source: object,
        provider: ProviderId,
        *,
        account_id: str | None,
        existing: Account | None,
        revision: str | None,
    ) -> Source:
        if source is None:
            return Source(kind=None, ref=None)
        source = validate.keys(source, _SOURCE_KEYS, required=("credential_kind",))
        kind = validate.kind(source["credential_kind"], provider)
        credits = supports_prepaid_credits(provider, kind)
        if not set(source) <= (_KIND_KEYS[kind] | _CREDITS_KEYS if credits else _KIND_KEYS[kind]):
            raise validate.invalid()
        if kind in (CredentialKind.CLAUDE_CODE_FILE, CredentialKind.CODEX_AUTH_FILE):
            if "reference" in source:
                reference = validate.reference(kind, source["reference"])
            elif credits and existing is not None and existing.credential_kind == kind:
                # The saved login file (its path is never sent to the page), so a
                # prepaid-credits organization can change without naming the path.
                reference = existing.credential_ref
            else:
                raise OperationError(422, "invalid_reference")
            result = Source(kind=kind, ref=reference)
        elif kind in _SECRET_KINDS:
            result = self._secret_source(source, kind, existing)
            if provider == ProviderId.CLAUDE_SUBSCRIPTION and not credits:
                # Prepaid credits are read only through a Claude login, never an API key.
                result.organization = None
        else:
            return self._choice_source(source, kind, provider, account_id, existing, revision)
        if credits:
            try:
                self._credits_organization(source, result, provider, account_id, existing, revision)
            except BaseException:
                result.secret = None
                raise
        return result

    @staticmethod
    def _secret_source(source: dict, kind: CredentialKind, existing: Account | None) -> Source:
        organization = existing.organization_id if existing is not None else None
        if "secret" not in source and "persist" not in source:
            if existing is not None and existing.credential_kind == kind:
                # Same kind without a new secret keeps the saved reference.
                return Source(
                    kind=kind,
                    ref=existing.credential_ref,
                    selector=existing.credential_selector,
                    organization=organization,
                )
            raise OperationError(422, "secret_required")
        if "secret" not in source:
            raise OperationError(422, "secret_required")
        if "persist" not in source:
            raise OperationError(422, "persist_required")
        persist = validate.boolean(source["persist"])
        secret = validate.secret(kind, source["secret"])
        # A valid placeholder; AccountService.save replaces it with a fresh ref.
        return Source(
            kind=kind,
            ref=f"session:{uuid4()}",
            organization=organization,
            secret=secret,
            persist=persist,
        )

    def _credits_organization(
        self,
        source: dict,
        result: Source,
        provider: ProviderId,
        account_id: str | None,
        existing: Account | None,
        revision: str | None,
    ) -> None:
        """Set the optional Claude subscription prepaid-credits organization.

        Only an explicit choice from a prepare record made for this same login sets
        one; ``"keep"`` (or omission) keeps the saved one only while the login is
        unchanged, and ``"none"`` clears it. Nothing is ever selected implicitly.
        """
        saved = existing.organization_id if existing is not None else None
        unchanged = same_login(
            existing, provider, result.kind, result.ref, new_secret=result.secret is not None
        )
        if "prepare_id" in source or "choice_id" in source:
            if "organization" in source:
                raise validate.invalid()
            if "prepare_id" not in source or "choice_id" not in source:
                raise OperationError(422, "selection_required")
            record = self.records.get_required(source["prepare_id"])
            choice = validate.string(source["choice_id"])
            record.check_binding(provider, result.kind, account_id, revision)
            # The choice is bound to the exact login that was read.
            if result.secret is not None:
                if record.secret_digest is None or not hmac.compare_digest(
                    record.secret_digest, self.records.digest(result.secret)
                ):
                    raise OperationError(410, "prepare_expired")
            elif record.secret_digest is not None or record.reference != result.ref:
                raise OperationError(410, "prepare_expired")
            result.organization = record.selection(choice)
            result.record = record
            return
        if "organization" in source:
            mode = validate.string(source["organization"])
            if mode == "none":
                result.organization = None
                return
            if mode != "keep":
                raise validate.invalid()
            if saved is None or not unchanged:
                raise OperationError(422, "organization_reselect_required")
            result.organization = saved
            return
        if saved is not None and not unchanged:
            # A changed login must re-select (or explicitly clear) the organization.
            raise OperationError(422, "organization_reselect_required")
        result.organization = saved

    def _choice_source(
        self,
        source: dict,
        kind: CredentialKind,
        provider: ProviderId,
        account_id: str | None,
        existing: Account | None,
        revision: str | None,
    ) -> Source:
        if "prepare_id" not in source or "choice_id" not in source:
            raise OperationError(422, "selection_required")
        record = self.records.get_required(source["prepare_id"])
        choice = validate.string(source["choice_id"])
        record.check_binding(provider, kind, account_id, revision)
        value = record.selection(choice)
        if kind == CredentialKind.GROK_AUTH_FILE:
            return Source(kind=kind, ref=record.reference, selector=value, record=record)
        if record.temp_ref is None:
            # Organization-only change: the record was made for this account at this
            # revision from its saved Console session, which is kept.
            if "persist" in source or existing is None or existing.credential_ref is None:
                raise validate.invalid()
            return Source(kind=kind, ref=existing.credential_ref, organization=value, record=record)
        if "persist" not in source:
            raise OperationError(422, "persist_required")
        persist = validate.boolean(source["persist"])
        return Source(
            kind=kind, ref=f"session:{uuid4()}", organization=value, persist=persist, record=record
        )

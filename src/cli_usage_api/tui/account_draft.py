"""Convert form fields into account metadata. Never hold a credential value here."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from uuid import uuid4

from cli_usage_api.account_input import (
    NO_ORGANIZATION,
    AccountFlowError,
    same_login,
    validate_reference,
)
from cli_usage_api.core.policy import supports_prepaid_credits
from cli_usage_api.domain import (
    Account,
    CredentialKind,
    DomainError,
    ProviderId,
    default_poll_interval_seconds,
    openai_organization_id,
)
from cli_usage_api.login import FILE_KINDS


@dataclass(frozen=True, slots=True, repr=False)
class AccountDraft:
    """An unselected organization means keep. An explicit 'none' drops prepaid credits."""

    original: Account | None
    account_id: str
    provider: ProviderId
    label: str
    kind: CredentialKind | None
    reference: str
    scope: str | None
    organization: str | None
    has_secret: bool

    def _reference(self) -> str | None:
        if self.kind is None:
            return None
        if self.kind in FILE_KINDS:
            ref = self.reference.strip()
            # Existing paths remain valid on metadata-only edits.
            if same_login(self.original, self.provider, self.kind, ref, new_secret=False):
                return ref
            return validate_reference(self.kind, ref)
        if self.original and self.original.credential_kind == self.kind:
            return self.original.credential_ref
        if not self.has_secret:
            raise AccountFlowError("Enter a new secret for the selected source kind.")
        # AccountService replaces this placeholder before committing the config.
        return f"session:{uuid4()}"

    def _organization(self) -> str | None:
        if self.provider == ProviderId.OPENAI_PLATFORM:
            try:
                return openai_organization_id(self.organization)
            except DomainError:
                raise AccountFlowError(
                    "Enter the OpenAI organization ID (org- followed by 8-64 letters or digits) "
                    "from the platform.openai.com organization settings.",
                    code="invalid_organization",
                ) from None
        if self.provider == ProviderId.CLAUDE_SUBSCRIPTION:
            if (
                not supports_prepaid_credits(self.provider, self.kind)
                or self.organization == NO_ORGANIZATION
            ):
                return None
        elif self.provider != ProviderId.CLAUDE_PLATFORM:
            return None
        if self.organization is None and self.original and self.original.provider == self.provider:
            return self.original.organization_id
        return self.organization

    def account(self) -> Account:
        original = self.original
        ref = self._reference()
        scope = self.scope
        if (
            scope is None
            and original
            and same_login(original, self.provider, self.kind, ref, new_secret=self.has_secret)
        ):
            scope = original.credential_selector
        return Account(
            id=self.account_id,
            provider=self.provider,
            label=self.label,
            credential_kind=self.kind,
            credential_ref=ref,
            credential_selector=scope,
            organization_id=self._organization(),
            enabled=original.enabled if original else True,
            poll_interval_seconds=(
                original.poll_interval_seconds
                if original
                else default_poll_interval_seconds(self.provider)
            ),
        )

    def validate_selection(
        self,
        draft: Account,
        *,
        organizations: Collection[str],
        credit_organizations: Collection[str],
    ) -> bool:
        """Check explicit choices before saving. Return whether replacement needs confirmation."""
        original = self.original
        changed = not same_login(
            original, self.provider, self.kind, draft.credential_ref, new_secret=self.has_secret
        )
        needs_choice = (
            changed or original is None or draft.organization_id != original.organization_id
        )
        if (
            self.kind == CredentialKind.CONSOLE_SESSION
            and needs_choice
            and (self.organization is None or self.organization not in organizations)
        ):
            raise AccountFlowError("Discover and explicitly select a Console organization first.")
        if self.kind == CredentialKind.GROK_AUTH_FILE and not draft.credential_selector:
            raise AccountFlowError("Discover and explicitly select a Grok scope first.")
        if (
            self.provider == ProviderId.CLAUDE_SUBSCRIPTION
            and draft.organization_id
            and needs_choice
            and self.organization not in credit_organizations
        ):
            raise AccountFlowError(
                "The login changed: Discover and explicitly select the prepaid-credits "
                "organization again, or choose no organization."
            )
        return original is not None and changed

"""Account editor and command prompt copy shared by the terminal surfaces."""

from cli_usage_api.domain import CredentialKind, ProviderId

PROVIDERS = {
    ProviderId.CLAUDE_SUBSCRIPTION: "Claude subscription",
    ProviderId.CLAUDE_PLATFORM: "Claude Platform",
    ProviderId.CODEX_SUBSCRIPTION: "Codex subscription",
    ProviderId.GROK_SUBSCRIPTION: "Grok subscription",
    ProviderId.OPENAI_PLATFORM: "OpenAI Platform",
}
KINDS = {
    CredentialKind.CLAUDE_CODE_FILE: "External Claude Code file",
    CredentialKind.GROK_AUTH_FILE: "External Grok auth file",
    CredentialKind.CODEX_AUTH_FILE: "External Codex auth file",
    CredentialKind.CONSOLE_SESSION: "Console session (not an API key)",
    CredentialKind.OPENAI_PLATFORM_SESSION: "OpenAI Platform dashboard session key (not an API key)",
    CredentialKind.MANUAL_BEARER: "Manual bearer",
    CredentialKind.API_KEY: "API key — local storage only, no quota reads",
}
GUIDANCE = {
    ProviderId.CLAUDE_SUBSCRIPTION: (
        "Reconnect using Claude Code login with user:profile scope, then retry. "
        "A missing user:profile scope requires signing in again; an API key does not enable quotas. "
        "For prepaid credits, edit the account, explicitly Discover the organization and select it."
    ),
    ProviderId.CLAUDE_PLATFORM: (
        "Replace the Console session, explicitly Discover organizations and select one. "
        "API keys do not enable prepaid balance reads."
    ),
    ProviderId.GROK_SUBSCRIPTION: (
        "Sign in again with Grok, select the intended auth-file scope, then retry. "
        "API keys are local storage only."
    ),
    ProviderId.CODEX_SUBSCRIPTION: (
        "Run codex login with file-backed credential storage, then select default or auth.json. "
        "CODEX_HOME/auth.json (otherwise ~/.codex/auth.json) is read only; API keys, manual "
        "bearers and keyring-only Codex login are unsupported. Reconnect after signing in again."
    ),
    ProviderId.OPENAI_PLATFORM: (
        "Sign in at platform.openai.com, copy a new dashboard session key, then edit this account "
        "and paste it. Session keys expire within days and are never refreshed here. Enter the "
        "organization ID (org-...) from the organization settings. API keys (sk-...) do not work."
    ),
}

CONSOLE_SESSION_WARNING = (
    "High-sensitivity account session: enter only the sessionKey value. "
    "Do not enter your password, a full Cookie header, or a HAR file."
)

OPENAI_SESSION_WARNING = (
    "High-sensitivity account session: this is the platform.openai.com dashboard session key. "
    "It grants full dashboard access to the account (billing, purchases, creating API keys); "
    "treat it like a password session. Paste only the token value; never your password, a "
    "full Cookie or Authorization header, or a HAR file. It expires within days and must be "
    "pasted again (no refresh). It is stored only in the encrypted OS store or kept for this "
    "session only. This app performs only one read-only GET of the credit balance. "
    "API keys (sk-...) do not work here."
)

CREDITS_ORGANIZATION_HELP = (
    "Optional prepaid credits: Discover reads the signed-in profile (read-only) and lists its "
    "organization. Selecting it adds one read-only prepaid-credits request to each refresh; "
    "nothing is selected automatically. Choose no organization to skip that request."
)


STORAGE_LABELS = {
    "external_file": "external credential reference",
    "session": "session only",
    "keyring": "stored securely",
    "none": "no credential",
}

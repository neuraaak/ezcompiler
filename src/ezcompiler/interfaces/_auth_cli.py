# ///////////////////////////////////////////////////////////////
# AUTH_CLI - `ezcompiler auth` command group
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""CLI commands for managing credentials in the OS keyring.

Provides ``ezcompiler auth login|status|logout|switch|refresh`` inspired by
``gh auth`` and ``glab auth``. Secrets are never accepted as CLI arguments,
never echoed during interactive prompts, and never written to project files.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import contextlib
import sys
import webbrowser
from typing import Annotated, Literal

# Third-party imports
import typer

# Local imports
from .._types import AuthProvider
from ..services import AuthService
from ..shared import DEFAULT_ACCOUNT, ResolvedCredentials
from ..shared.exceptions import AuthError, CredentialValidationError

# ///////////////////////////////////////////////////////////////
# TYPER APP
# ///////////////////////////////////////////////////////////////

auth_app = typer.Typer(
    help=(
        "Manage credentials in the OS keyring (GitHub, GitLab, Bitbucket Cloud, "
        "Cloudflare R2, upload server).\n\n"
        "Secrets are stored only in a trusted OS credential store (Windows "
        "Credential Manager + DPAPI, macOS Keychain, Secret Service, KWallet) "
        "and never written to project files."
    )
)

_ProviderChoice = Literal["github", "gitlab", "bitbucket", "r2", "server"]

# ///////////////////////////////////////////////////////////////
# HELPERS
# ///////////////////////////////////////////////////////////////


def _is_interactive() -> bool:
    """Return True when stdin is a TTY and not running inside CI."""
    if AuthService.is_ci_environment():
        return False
    isatty = getattr(sys.stdin, "isatty", None)
    return bool(isatty and isatty())


def _require_interactive(provider: str) -> None:
    """Abort cleanly when interactive prompting is impossible (CI/headless)."""
    if _is_interactive():
        return
    raise AuthError(
        f"Interactive login for '{provider}' is disabled in non-interactive/CI "
        "environments. Export the provider's environment variables directly, or "
        "pipe a token with `--with-token`."
    )


def _read_stdin_secret(label: str) -> str:
    """Read a secret from stdin without echoing it."""
    value = sys.stdin.read().strip()
    if not value:
        raise CredentialValidationError(f"No {label} received on standard input.")
    return value


def _prompt_secret(prompt_text: str, provider: str) -> str:
    """Prompt interactively for a secret with hidden input."""
    _require_interactive(provider)
    value = str(typer.prompt(prompt_text, hide_input=True)).strip()
    if not value:
        raise CredentialValidationError(f"{prompt_text} cannot be empty.")
    return value


def _prompt_public(prompt_text: str, provider: str) -> str:
    """Prompt interactively for a non-secret parameter (email, endpoint, etc.)."""
    _require_interactive(provider)
    value = str(typer.prompt(prompt_text)).strip()
    if not value:
        raise CredentialValidationError(f"{prompt_text} cannot be empty.")
    return value


def _build_token_credentials(
    provider: AuthProvider,
    *,
    host: str,
    account: str,
    with_token: bool,
    email: str | None,
    access_token_mode: bool,
    endpoint: str | None,
    account_id: str | None,
    access_key_id: str | None,
    username: str | None,
) -> ResolvedCredentials:
    """Collect and structure credentials for token/key-based login."""
    if provider == "github":
        token = (
            _read_stdin_secret("GitHub token")
            if with_token
            else _prompt_secret("GitHub personal access token", provider)
        )
        return ResolvedCredentials(
            provider="github",
            host=host,
            source="keyring",
            auth_method="token",
            account=account,
            secret=token,
        )

    if provider == "gitlab":
        token = (
            _read_stdin_secret("GitLab token")
            if with_token
            else _prompt_secret(f"GitLab personal access token ({host})", provider)
        )
        return ResolvedCredentials(
            provider="gitlab",
            host=host,
            source="keyring",
            auth_method="token",
            account=account,
            secret=token,
            endpoint=f"https://{host}",
        )

    if provider == "bitbucket":
        return _build_bitbucket_credentials(
            host=host,
            account=account,
            with_token=with_token,
            email=email,
            access_token_mode=access_token_mode,
        )

    if provider == "r2":
        return _build_r2_credentials(
            account=account,
            with_token=with_token,
            endpoint=endpoint,
            account_id=account_id,
            access_key_id=access_key_id,
        )

    return _build_server_credentials(
        host=host,
        account=account,
        with_token=with_token,
        endpoint=endpoint,
        username=username,
    )


def _build_bitbucket_credentials(
    *,
    host: str,
    account: str,
    with_token: bool,
    email: str | None,
    access_token_mode: bool,
) -> ResolvedCredentials:
    """Build Bitbucket Cloud Basic (API token) or Bearer (Access token) creds."""
    if access_token_mode:
        if email:
            raise typer.BadParameter(
                "--email cannot be combined with --access-token (Bearer mode)."
            )
        token = (
            _read_stdin_secret("Bitbucket access token")
            if with_token
            else _prompt_secret(
                "Bitbucket Repository/Workspace Access Token", "bitbucket"
            )
        )
        return ResolvedCredentials(
            provider="bitbucket",
            host=host,
            source="keyring",
            auth_method="bearer",
            account=account,
            secret=token,
        )

    resolved_email = (email or "").strip() or _prompt_public(
        "Atlassian account email", "bitbucket"
    )
    token = (
        _read_stdin_secret("Bitbucket API token")
        if with_token
        else _prompt_secret("Atlassian API token (with Bitbucket scopes)", "bitbucket")
    )
    return ResolvedCredentials(
        provider="bitbucket",
        host=host,
        source="keyring",
        auth_method="basic",
        account=account,
        username=resolved_email,
        secret=token,
    )


def _build_r2_credentials(
    *,
    account: str,
    with_token: bool,
    endpoint: str | None,
    account_id: str | None,
    access_key_id: str | None,
) -> ResolvedCredentials:
    """Build Cloudflare R2 S3 credentials."""
    resolved_endpoint = (endpoint or "").strip()
    resolved_account_id = (account_id or "").strip()
    if not resolved_endpoint and not resolved_account_id:
        resolved_account_id = _prompt_public("Cloudflare R2 Account ID", "r2")

    endpoint_url, _host = AuthService.normalize_r2_endpoint(
        endpoint=resolved_endpoint, account_id=resolved_account_id
    )
    ak = (access_key_id or "").strip() or _prompt_secret("R2 Access Key ID", "r2")
    sk = (
        _read_stdin_secret("R2 Secret Access Key")
        if with_token
        else _prompt_secret("R2 Secret Access Key", "r2")
    )
    return ResolvedCredentials(
        provider="r2",
        host="r2.cloudflarestorage.com",
        source="keyring",
        auth_method="s3_sigv4",
        account=account,
        access_key_id=ak,
        secret=sk,
        endpoint=endpoint_url,
    )


def _build_server_credentials(
    *,
    host: str,
    account: str,
    with_token: bool,
    endpoint: str | None,
    username: str | None,
) -> ResolvedCredentials:
    """Build upload server Bearer API key or Basic credentials."""
    resolved_user = (username or "").strip()
    if resolved_user:
        password = (
            _read_stdin_secret("server password")
            if with_token
            else _prompt_secret(f"Server password for {resolved_user}", "server")
        )
        return ResolvedCredentials(
            provider="server",
            host=host,
            source="keyring",
            auth_method="basic",
            account=account,
            username=resolved_user,
            secret=password,
            endpoint=(endpoint or "").strip(),
        )
    api_key = (
        _read_stdin_secret("server API key")
        if with_token
        else _prompt_secret("Upload server API key", "server")
    )
    return ResolvedCredentials(
        provider="server",
        host=host,
        source="keyring",
        auth_method="bearer",
        account=account,
        secret=api_key,
        endpoint=(endpoint or "").strip(),
    )


# ///////////////////////////////////////////////////////////////
# COMMANDS
# ///////////////////////////////////////////////////////////////


@auth_app.command("login")
def auth_login_command(
    provider: Annotated[
        _ProviderChoice,
        typer.Argument(help="Target provider (github, gitlab, bitbucket, r2, server)."),
    ],
    hostname: Annotated[
        str | None,
        typer.Option(
            "--hostname",
            "-H",
            help="Self-hosted hostname (for gitlab, e.g. gitgud.io, or server).",
        ),
    ] = None,
    account: Annotated[
        str,
        typer.Option("--account", "-a", help="Local account profile label."),
    ] = DEFAULT_ACCOUNT,
    with_token: Annotated[
        bool,
        typer.Option(
            "--with-token",
            help="Read the secret token/key from standard input (non-interactive).",
        ),
    ] = False,
    device: Annotated[
        bool,
        typer.Option(
            "--device",
            help="Use OAuth 2.0 Device Flow (supported on github and gitlab >= 17.1).",
        ),
    ] = False,
    client_id: Annotated[
        str | None,
        typer.Option(
            "--client-id",
            help="Public OAuth application client_id for --device.",
        ),
    ] = None,
    scope: Annotated[
        list[str] | None,
        typer.Option(
            "--scope",
            help="OAuth scope to request with --device (repeatable).",
        ),
    ] = None,
    email: Annotated[
        str | None,
        typer.Option("--email", help="Atlassian account email (bitbucket API token)."),
    ] = None,
    access_token: Annotated[
        bool,
        typer.Option(
            "--access-token",
            help="Use a Bitbucket Repository/Workspace Access Token (Bearer auth).",
        ),
    ] = False,
    repo: Annotated[
        str | None,
        typer.Option(
            "--repo",
            help="Optional workspace/repo to validate Bitbucket access against.",
        ),
    ] = None,
    endpoint: Annotated[
        str | None,
        typer.Option("--endpoint", help="Custom R2 S3 endpoint or upload server URL."),
    ] = None,
    account_id: Annotated[
        str | None,
        typer.Option("--account-id", help="Cloudflare R2 account ID."),
    ] = None,
    bucket: Annotated[
        str | None,
        typer.Option(
            "--bucket",
            help="Target R2 bucket name for HeadBucket credential validation.",
        ),
    ] = None,
    access_key_id: Annotated[
        str | None,
        typer.Option("--access-key-id", help="Cloudflare R2 Access Key ID."),
    ] = None,
    username: Annotated[
        str | None,
        typer.Option("--username", help="Username for server Basic authentication."),
    ] = None,
    no_browser: Annotated[
        bool,
        typer.Option(
            "--no-browser",
            help="Do not automatically open the browser during --device login.",
        ),
    ] = False,
) -> None:
    """Authenticate and store validated credentials in the OS keyring."""
    if device and with_token:
        raise typer.BadParameter("--device and --with-token are mutually exclusive.")

    try:
        AuthService.ensure_writable_store()
        normalized_host = AuthService.normalize_host(provider, hostname or endpoint)

        if device:
            prompt = AuthService.start_device_login(
                provider,
                host=normalized_host,
                client_id=client_id,
                scopes=tuple(scope or ()),
            )
            url_to_open = prompt.verification_uri_complete or prompt.verification_uri
            typer.echo(
                f"One-time verification code: {prompt.user_code}\n"
                f"Open {prompt.verification_uri} in your browser to authorize."
            )
            if not no_browser and not AuthService.is_ci_environment():
                with contextlib.suppress(OSError, RuntimeError, webbrowser.Error):
                    webbrowser.open(url_to_open, new=2)
            entry = AuthService.complete_device_login(prompt, account=account)
        else:
            creds = _build_token_credentials(
                provider,
                host=normalized_host,
                account=account,
                with_token=with_token,
                email=email,
                access_token_mode=access_token,
                endpoint=endpoint,
                account_id=account_id,
                access_key_id=access_key_id,
                username=username,
            )
            entry = AuthService.login_with_credentials(creds, bucket=bucket, repo=repo)
    except AuthError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc

    identity = f" as {entry.username}" if entry.username else ""
    typer.echo(
        f"Authenticated with {entry.provider} ({entry.host}){identity} "
        f"[account: {entry.account}, method: {entry.auth_method}]."
    )


@auth_app.command("status")
def auth_status_command(
    provider: Annotated[
        _ProviderChoice | None,
        typer.Argument(help="Optional provider filter."),
    ] = None,
    hostname: Annotated[
        str | None,
        typer.Option("--hostname", "-H", help="Optional hostname filter."),
    ] = None,
    verify: Annotated[
        bool,
        typer.Option(
            "--verify",
            help="Validate active credentials remotely against the provider.",
        ),
    ] = False,
    bucket: Annotated[
        str | None,
        typer.Option("--bucket", help="Target R2 bucket when using --verify."),
    ] = None,
    repo: Annotated[
        str | None,
        typer.Option("--repo", help="Target Bitbucket repo when using --verify."),
    ] = None,
) -> None:
    """Show OS keyring health and configured credentials (never prints secrets)."""
    try:
        health = AuthService.check_backend()
        dpapi_note = " + Windows DPAPI" if health.dpapi_enabled else ""
        if health.trusted and health.available:
            typer.echo(f"Keyring backend: {health.backend_name}{dpapi_note} (trusted)")
        else:
            typer.echo(
                f"Keyring backend: {health.backend_name} (unavailable: {health.reason})"
            )

        statuses = AuthService.get_status(provider, host=hostname)
        if not statuses:
            target = f" for {provider}" if provider else ""
            typer.echo(f"No credentials configured{target}.")
            return

        for item in statuses:
            marker = "*" if item.active else " "
            user_part = f" user={item.username}" if item.username else ""
            endpoint_part = f" endpoint={item.endpoint}" if item.endpoint else ""
            expiry_part = ""
            if item.expires_at:
                state = "EXPIRED" if item.expired else f"expires={item.expires_at}"
                expiry_part = f" [{state}]"
            typer.echo(
                f" {marker} {item.provider:<10} {item.host:<30} "
                f"account={item.account:<10} source={item.source:<7} "
                f"method={item.auth_method}{user_part}{endpoint_part}{expiry_part}"
            )

        if verify:
            checked_providers = (
                [provider]
                if provider is not None
                else sorted({s.provider for s in statuses if s.active})
            )
            for prov in checked_providers:
                validated = AuthService.verify_active_credentials(
                    prov, host=hostname, bucket=bucket, repo=repo
                )
                who = f" ({validated.username})" if validated.username else ""
                typer.echo(f"Verified {validated.provider} ({validated.host}){who}: OK")
    except AuthError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc


@auth_app.command("logout")
def auth_logout_command(
    provider: Annotated[
        _ProviderChoice,
        typer.Argument(help="Provider to remove from the local OS keyring."),
    ],
    hostname: Annotated[
        str | None,
        typer.Option(
            "--hostname", "-H", help="Self-hosted hostname (for gitlab/server)."
        ),
    ] = None,
    account: Annotated[
        str | None,
        typer.Option("--account", "-a", help="Specific account profile to remove."),
    ] = None,
) -> None:
    """Remove locally stored credentials from the OS keyring."""
    try:
        normalized_host = AuthService.normalize_host(provider, hostname)
        removed = AuthService.delete_credentials(
            provider, host=normalized_host, account=account
        )
        revoke_link = AuthService.revocation_url(provider, host=normalized_host)
    except AuthError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc

    if not removed:
        typer.echo(
            f"No locally stored {provider} credentials found for {normalized_host}."
        )
        return

    typer.echo(f"Removed local {provider} credentials for {normalized_host}.")
    typer.echo(
        "Note: logout removes credentials from your local keyring only; "
        "it does not revoke the token remotely."
    )
    if revoke_link:
        typer.echo(f"Revoke the token on the provider website: {revoke_link}")


@auth_app.command("switch")
def auth_switch_command(
    provider: Annotated[
        _ProviderChoice,
        typer.Argument(help="Provider whose active account to switch."),
    ],
    account: Annotated[
        str,
        typer.Argument(help="Registered account label to activate."),
    ],
    hostname: Annotated[
        str | None,
        typer.Option(
            "--hostname", "-H", help="Self-hosted hostname (for gitlab/server)."
        ),
    ] = None,
) -> None:
    """Switch the active stored account for a provider and host."""
    try:
        entry = AuthService.switch_account(provider, account, host=hostname)
    except AuthError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc

    typer.echo(
        f"Active {entry.provider} ({entry.host}) account switched to '{entry.account}'."
    )


@auth_app.command("refresh")
def auth_refresh_command(
    provider: Annotated[
        _ProviderChoice,
        typer.Argument(help="Provider whose stored OAuth token to refresh."),
    ],
    hostname: Annotated[
        str | None,
        typer.Option("--hostname", "-H", help="Self-hosted hostname (for gitlab)."),
    ] = None,
    account: Annotated[
        str | None,
        typer.Option("--account", "-a", help="Account profile to refresh."),
    ] = None,
) -> None:
    """Refresh an expiring OAuth credential stored in the OS keyring."""
    try:
        entry = AuthService.refresh_credentials(
            provider, host=hostname, account=account
        )
    except AuthError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc

    typer.echo(
        f"Refreshed {entry.provider} ({entry.host}) credentials "
        f"[account: {entry.account}]."
    )

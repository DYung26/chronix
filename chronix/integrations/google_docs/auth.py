"""Authentication strategies for Google Docs API."""

from abc import ABC, abstractmethod
from pathlib import Path
from urllib.parse import parse_qs, urlparse
import json
import socket
import webbrowser

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google.oauth2 import service_account
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build


SCOPES = [
    "https://www.googleapis.com/auth/documents",
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/calendar.events",
]


class AuthStrategy(ABC):
    """Abstract base class for Google Docs authentication strategies."""
    
    @abstractmethod
    def get_credentials(self, interactive: bool = True):
        """Return usable credentials, optionally allowing interactive auth."""
        pass

    def get_service(self, interactive: bool = True):
        """Return an authenticated Google Docs API service."""
        raise NotImplementedError


class OAuthAuth(AuthStrategy):
    """OAuth 2.0 authentication for installed/CLI applications."""

    def __init__(
        self,
        credentials_path: Path,
        token_path: Path,
        scopes: list[str] = SCOPES
    ):
        self.credentials_path = credentials_path
        self.token_path = token_path
        self.scopes = scopes
        self._credentials = None
        self._token_mtime: int | None = None

    def _current_token_mtime(self) -> int | None:
        try:
            return self.token_path.stat().st_mtime_ns
        except OSError:
            return None

    def _load_token_from_disk(self):
        mtime = self._current_token_mtime()
        if mtime is None:
            return None
        creds = Credentials.from_authorized_user_file(str(self.token_path), self.scopes)
        self._credentials = creds
        self._token_mtime = mtime
        return creds

    def _save_token_to_disk(self, creds) -> None:
        self.token_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.token_path, "w") as token_file:
            token_file.write(creds.to_json())
        self._credentials = creds
        self._token_mtime = self._current_token_mtime()

    def start_manual_oauth(self) -> dict:
        """Start a browserless/dashboard OAuth session and return authorization metadata."""
        if not self.credentials_path.exists():
            raise FileNotFoundError(
                f"OAuth credentials not found at {self.credentials_path}. "
                "Download OAuth client credentials from Google Cloud Console."
            )
        with open(self.credentials_path, encoding="utf-8") as credentials_file:
            client_config = json.load(credentials_file)
        if "installed" not in client_config:
            raise RuntimeError(
                "Browserless OAuth requires an installed-app OAuth client in "
                f"{self.credentials_path}. A web client needs a reachable, registered HTTPS callback."
            )

        flow = InstalledAppFlow.from_client_secrets_file(str(self.credentials_path), self.scopes)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]

        redirect_uri = f"http://localhost:{port}/"
        flow.redirect_uri = redirect_uri
        authorization_url, expected_state = flow.authorization_url(
            access_type="offline",
            prompt="consent",
        )
        return {
            "flow": flow,
            "auth_url": authorization_url,
            "state": expected_state,
            "port": port,
            "redirect_uri": redirect_uri,
        }

    def complete_manual_oauth(self, session: dict, callback_url: str):
        """Validate a pasted loopback callback URL, exchange for tokens, and persist them."""
        parsed = urlparse(callback_url.strip())
        query = parse_qs(parsed.query)
        expected_port = session["port"]
        expected_state = session["state"]
        if (
            parsed.scheme != "http"
            or parsed.hostname not in {"localhost", "127.0.0.1"}
            or parsed.port != expected_port
            or parsed.path not in {"/", ""}
            or not query.get("code")
            or query.get("state", [None])[0] != expected_state
        ):
            raise ValueError(
                "The pasted URL is not the expected OAuth callback or its state does not match. "
                "Start sign-in again and paste the full localhost redirect URL after approval."
            )

        flow = session["flow"]
        flow.fetch_token(authorization_response=callback_url.strip().replace("http://", "https://", 1))
        self._save_token_to_disk(flow.credentials)
        return flow.credentials

    def get_credentials(self, interactive: bool = True):
        """Return usable OAuth credentials, optionally allowing interactive auth.

        Existing credentials are always loaded first, and reloaded automatically
        when ``token.json`` changes on disk (for example, after CLI or dashboard
        re-authentication in another process). Expired credentials with a
        refresh token are refreshed before interactive authentication is considered.
        MCP and API callers pass ``interactive=False`` so a missing/unrefreshable
        credential never attempts to launch a browser.
        """
        disk_mtime = self._current_token_mtime()
        if self._credentials is None or (
            disk_mtime is not None and disk_mtime != self._token_mtime
        ):
            creds = self._load_token_from_disk()
        else:
            creds = self._credentials

        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                try:
                    creds.refresh(Request())
                    self._save_token_to_disk(creds)
                except Exception as refresh_error:
                    print(f"\n[!] Token refresh failed: {refresh_error}")
                    print("[*] Re-authentication is required.\n")
                    self._credentials = None
                    self._token_mtime = None
                    # Re-check disk once in case another process wrote a fresh token concurrently.
                    latest_mtime = self._current_token_mtime()
                    if latest_mtime is not None and latest_mtime != disk_mtime:
                        creds = self._load_token_from_disk()
                    else:
                        creds = None

            if not creds or not creds.valid:
                if not interactive:
                    self._credentials = None
                    raise RuntimeError(
                        "Google authentication is unavailable without interactive authorization. "
                        "The stored credentials are missing, expired without a usable refresh token, "
                        "or could not be refreshed. Run Chronix from the CLI to re-authenticate."
                    )

                # Need full OAuth re-authentication
                if not self.credentials_path.exists():
                    raise FileNotFoundError(
                        f"OAuth credentials not found at {self.credentials_path}. "
                        "Download OAuth client credentials from Google Cloud Console."
                    )

                flow = InstalledAppFlow.from_client_secrets_file(
                    str(self.credentials_path), self.scopes
                )

                # A local-server OAuth callback only works when the browser can
                # reach the callback on this same machine. On a headless VPS, opening
                # its URL on a phone/laptop sends the loopback redirect to that other
                # device instead. Fall back to a manual loopback response: the user
                # pastes the final redirect URL back here, so the code exchange still
                # happens on this process without using Google's deprecated OOB flow.
                try:
                    webbrowser.get()
                except webbrowser.Error:
                    creds = _run_manual_oauth(self.credentials_path, self.scopes)
                else:
                    try:
                        creds = flow.run_local_server(port=0, open_browser=True)
                    except webbrowser.Error:
                        # A browser can be registered but unable to launch in SSH,
                        # container, or headless environments.
                        creds = _run_manual_oauth(self.credentials_path, self.scopes)
                self._save_token_to_disk(creds)

        return creds

    def get_service(self, interactive: bool = True):
        """Return an authenticated Google Docs API service."""
        return build("docs", "v1", credentials=self.get_credentials(interactive=interactive))


def _run_manual_oauth(credentials_path: Path, scopes: list[str]):
    """Authorize an installed-app OAuth client when no local browser can launch.

    The authorization page may be opened on another device. Because Google's
    installed-app flow redirects to loopback, the user copies the final redirect
    URL from that browser and pastes it here; the URL is validated before exchange.
    """
    with open(credentials_path, encoding="utf-8") as credentials_file:
        client_config = json.load(credentials_file)
    if "installed" not in client_config:
        raise RuntimeError(
            "Browserless OAuth requires an installed-app OAuth client in "
            f"{credentials_path}. A web client needs a reachable, registered HTTPS callback."
        )

    flow = InstalledAppFlow.from_client_secrets_file(str(credentials_path), scopes)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    flow.redirect_uri = f"http://localhost:{port}/"
    authorization_url, expected_state = flow.authorization_url(
        access_type="offline",
        prompt="consent",
    )
    print(
        "\n[*] No runnable browser detected. Open this URL on a device with a browser:\n"
        f"{authorization_url}\n\n"
        "After approving access, the browser may report that localhost could not be "
        "reached. Copy its full localhost redirect URL from the address bar and paste "
        "it below. Do not paste the original authorization URL.\n"
    )
    callback_url = input("Paste the full localhost redirect URL: ").strip()
    parsed = urlparse(callback_url)
    query = parse_qs(parsed.query)
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"localhost", "127.0.0.1"}
        or parsed.port != port
        or parsed.path not in {"/", ""}
        or not query.get("code")
        or query.get("state", [None])[0] != expected_state
    ):
        raise ValueError(
            "The pasted URL is not the expected OAuth callback or its state does not match. "
            "Run sync again and paste the full localhost redirect URL after approval."
        )

    # Match google-auth-oauthlib's local-server strategy before oauthlib validates state.
    flow.fetch_token(authorization_response=callback_url.replace("http://", "https://", 1))
    return flow.credentials


class ServiceAccountAuth(AuthStrategy):
    """Service account authentication for Google Docs API."""

    def __init__(self, credentials_path: Path, scopes: list[str] = SCOPES):
        self.credentials_path = credentials_path
        self.scopes = scopes
        self._credentials = None

    def get_credentials(self, interactive: bool = True):
        """Return service-account credentials."""
        if not self.credentials_path.exists():
            raise FileNotFoundError(
                f"Service account credentials not found at {self.credentials_path}"
            )

        if self._credentials is None:
            self._credentials = service_account.Credentials.from_service_account_file(
                str(self.credentials_path), scopes=self.scopes
            )
        return self._credentials

    def get_service(self, interactive: bool = True):
        """Return an authenticated Google Docs API service."""
        creds = self.get_credentials(interactive=interactive)
        http = AuthorizedHttp(creds, http=httplib2.Http(timeout=30))
        return build("docs", "v1", http=http)


def get_default_auth_strategy() -> AuthStrategy:
    """Returns the default authentication strategy based on available credentials."""
    config_dir = Path.home() / ".config" / "chronix" / "google"

    oauth_creds = config_dir / "credentials.json"
    oauth_token = config_dir / "token.json"
    service_account_creds = config_dir / "service_account.json"

    if service_account_creds.exists():
        return ServiceAccountAuth(service_account_creds)

    if oauth_creds.exists() or oauth_token.exists():
        return OAuthAuth(oauth_creds, oauth_token)

    raise FileNotFoundError(
        f"No Google credentials found. Place one of:\n"
        f"  - OAuth credentials: {oauth_creds}\n"
        f"  - Service account: {service_account_creds}\n"
        f"Get credentials from: https://console.cloud.google.com/apis/credentials"
    )

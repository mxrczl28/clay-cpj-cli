"""Clay CPL CLI configuration."""

import json
import os
import urllib.request
from pathlib import Path


CLAY_API_BASE = "https://api.clay.com/v3"
CLAY_APP_ORIGIN = "https://app.clay.com"
CLAY_APP_REFERER = "https://app.clay.com/"
CLAY_FRONTEND_VERSION = "v20260518_222738Z_bc4ef1d5e6"
# Cloudflare in front of api.clay.com rejects the default "Python-urllib/x.y"
# User-Agent with a 403 "Attention Required" page (observed 2026-10-08 on
# actions/run-cpj-preview-enrichment). Send a regular browser User-Agent.
CLAY_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36"
)

ACTION_PACKAGE_ID = "e251a70e-46d7-4f3a-b3ef-a211ad3d8bd2"

PREVIEW_MAX_RESULTS = 50
DEFAULT_POLL_TIMEOUT = 120
DEFAULT_POLL_INTERVAL = 2
BULK_FETCH_BATCH_SIZE = 200

MAX_RETRIES = 3
# Every HTTP request gets a timeout. Without one, a connection that drops mid-read
# (flaky Wi-Fi) blocks forever - observed 2026-10-09: a full people search hung for
# 35 minutes at "Fetching records" after Clay had finished. Override with
# CLAY_CPL_HTTP_TIMEOUT (seconds).
CLAY_HTTP_TIMEOUT = int(os.environ.get("CLAY_CPL_HTTP_TIMEOUT", "120"))
RETRY_BACKOFF = [1, 2, 4]
SESSION_COOKIE_MAX_AGE_HOURS = 23

CLAY_CPL_DIR = Path.home() / ".clay-cpl"
CREDENTIALS_FILE = CLAY_CPL_DIR / "credentials.json"
SESSION_FILE = CLAY_CPL_DIR / "session.json"
RUNS_DIR = CLAY_CPL_DIR / "runs"
# Optional HTTP(S) proxy for every Clay request this tool sends, one URL like
# http://user:pass@host:port. Since 2026-12-04 Clay puts an AWS WAF challenge in
# front of the search action (HTTP 405, header x-clay-waf-action: challenge) for
# requests from data-center addresses; from a normal ISP address it passes.
# CLAY_CPL_PROXY overrides the file; CLAY_CPL_PROXY=off disables both.
PROXY_FILE = CLAY_CPL_DIR / "proxy"


def get_proxy_url():
    value = os.environ.get("CLAY_CPL_PROXY")
    if value is None and PROXY_FILE.exists():
        try:
            value = PROXY_FILE.read_text().strip()
        except OSError:
            value = None
    if not value or value.lower() == "off":
        return None
    return value


_opener = None


def open_url(req, timeout):
    """urllib.request.urlopen, routed through the Clay proxy when one is set.

    The proxy applies only to this tool's own Clay requests, not to other
    HTTPS traffic of a process that imports clay_cpl.
    """
    global _opener
    if _opener is None:
        proxy = get_proxy_url()
        if proxy:
            _opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": proxy, "https": proxy})
            )
        else:
            _opener = urllib.request.build_opener()
    return _opener.open(req, timeout=timeout)


def ensure_clay_cpl_dir():
    CLAY_CPL_DIR.mkdir(mode=0o700, exist_ok=True)


def ensure_runs_dir():
    ensure_clay_cpl_dir()
    RUNS_DIR.mkdir(mode=0o700, exist_ok=True)


def _load_credentials_file():
    if not CREDENTIALS_FILE.exists():
        return {}
    try:
        return json.loads(CREDENTIALS_FILE.read_text())
    except (json.JSONDecodeError, OSError):
        return {}


def save_credentials(email, password, workspace_id):
    ensure_clay_cpl_dir()
    CREDENTIALS_FILE.write_text(
        json.dumps({"email": email, "password": password, "workspace_id": workspace_id}, indent=2) + "\n"
    )
    CREDENTIALS_FILE.chmod(0o600)


def get_workspace_id():
    workspace_id = os.environ.get("CLAY_WORKSPACE_ID") or _load_credentials_file().get("workspace_id")
    if not workspace_id:
        raise RuntimeError(
            "CLAY_WORKSPACE_ID is not set. Run 'clay-cpl setup' or set the environment variable."
        )
    return str(workspace_id)


def get_session_cookie():
    return os.environ.get("CLAY_SESSION_COOKIE")


def get_credentials():
    email = os.environ.get("CLAY_EMAIL")
    password = os.environ.get("CLAY_PASSWORD")
    if email and password:
        return email, password
    creds = _load_credentials_file()
    return creds.get("email"), creds.get("password")

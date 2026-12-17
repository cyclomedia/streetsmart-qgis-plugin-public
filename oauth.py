# -*- coding: utf-8 -*-
#
# Street Smart for QGIS
# Copyright (C) 2026 Cyclomedia Technology B.V.
#
# Added in 2026 for the Qt6 / QGIS 4 port; see CHANGES.md.
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the
# Free Software Foundation, version 3 of the License.
#
# This program is distributed in the hope that it will be useful, but
# WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
# General Public License for more details.
#
# You should have received a copy of the GNU General Public License along
# with this program.  If not, see <https://www.gnu.org/licenses/>.

"""OAuth 2.0 / OpenID Connect authentication against Cyclomedia identity.

This module owns everything about the OAuth session on the QGIS side: building
the authorization request, exchanging the code, refreshing, storing the tokens
and handing them to the two consumers (the panorama viewer and the Atlas
recording WFS layer).

Facts this design rests on -- all measured against the live identity server
(see ARCHITECTURE.md), not assumed:

* The identity provider is ``https://identity.cyclomedia.com`` (IdentityServer;
  ``/.well-known/openid-configuration`` advertises the endpoints hard-coded
  below and ``S256`` PKCE).
* The plugin's client id is a **public** client: an ``authorization_code``
  exchange without a client secret is answered with ``invalid_grant`` (bad
  code) rather than ``invalid_client``, so the code exchange can be done here
  in Python.
* **Loopback redirect URIs are not registered** for this client -- neither
  ``http://localhost`` nor ``http://127.0.0.1`` in any spelling, so the
  RFC 8252 "native app" flow with a local HTTP listener cannot be used. Only
  Cyclomedia-hosted pages under the API base are registered (verified:
  ``.../api/v26.3/login.html``, ``.../api/v26.3/api-dotnet.html``, ``/login``).
  Bumping the API version moves this redirect URI (it is derived from
  ``STREETSMART_LOCATION``), so the client id must be one registered for the
  version in use -- this is why the v25.7-to-v26.2 bump attempt was reverted
  the first time around, before a client id for a non-v25.7 redirect existed.
  That is why the login runs in a browser window the plugin can watch
  (oauth_login.py) rather than in the user's system browser: the redirect
  lands on a page we do not control and the code has to be read off the URL.
* ``offline_access`` **is** granted to this client, so the login yields a
  refresh token and the session survives QGIS restarts without a new prompt.
* The Atlas recording WFS accepts these access tokens: an invalid bearer token
  is rejected with ``"Access token is missing or invalid"`` (a token-aware
  error), where an invalid Basic credential gets a ``WWW-Authenticate: Basic``
  challenge instead.

Refresh-token rotation: the viewer page runs its own oidc-client with
``automaticSilentRenew``, so while the viewer is open it -- not this module --
is the one refreshing, and it hands the rotated tokens back over the command
channel (``oauthuser``, see qgis_command_handler). The periodic refresh here
is therefore suppressed while the viewer is running.
"""
import base64
import hashlib
import json
import logging
import os
import secrets
import tempfile
import time
import urllib.parse

from qgis.PyQt.QtCore import (QByteArray, QObject, QTimer, QUrl,  # pylint: disable=import-error
                          pyqtSignal)
from qgis.PyQt.QtNetwork import QNetworkRequest  # pylint: disable=import-error
from qgis.core import (QgsBlockingNetworkRequest,  # pylint: disable=import-error
                       QgsNetworkAccessManager)

# Relative imports only, no absolute-import fallback: this module runs on the
# QGIS side exclusively (like utils.py, which it imports). The viewer and the
# login window are subprocesses and never import it.
from .logger import Logger, log, register_secret
from .settings import Settings
from .utils import child_output_log_path, start_python_script


logger = Logger(__name__).get()  # pylint: disable=invalid-name

AUTHORITY = "https://identity.cyclomedia.com"
AUTHORIZE_ENDPOINT = AUTHORITY + "/connect/authorize"
TOKEN_ENDPOINT = AUTHORITY + "/connect/token"  # nosec B105 - endpoint URL
USERINFO_ENDPOINT = AUTHORITY + "/connect/userinfo"

# Same scopes the Street Smart API itself requests, plus offline_access for the
# refresh token. Every one of these is accepted for the plugin's client id;
# scopes it is not entitled to (flyte_api, membership) make the authorization
# request fail outright, so do not add speculative ones here.
SCOPE = "openid accounts email roles profile offline_access"

# OAuth 2.0 token type (RFC 6750) the identity server issues.
BEARER = "Bearer"

# The claim the API checks before it lets a user in ("THIS_ACCOUNT_NO_ACCESS_TO
# _STREET_SMART" when absent), so the stored profile must carry it. It comes
# from the userinfo endpoint, which is why the login fetches userinfo instead of
# using the id_token claims alone.
_CLAIMS = "http://schemas.cyclomedia.com/ws/atlas/2013/12/identity/claims"
ACCOUNT_ID_CLAIM = _CLAIMS + "/accountid"
USER_ID_CLAIM = _CLAIMS + "/userid"

# Protocol claims oidc-client strips from the profile (filterProtocolClaims).
# Mirrored here so the injected user looks exactly like one the API produced.
# Do not add auth_time or azp: oidc-client keeps and compares both when the
# refresh-token response contains a new id_token.
_PROTOCOL_CLAIMS = frozenset({
    "nonce", "at_hash", "iat", "nbf", "exp", "aud", "iss", "c_hash",
})

# Refresh this long before the access token actually expires.
_REFRESH_MARGIN_S = 120
# Token and userinfo calls run on the GUI thread (the refresh timer, and the
# viewer's windowloaded reply), through QGIS's network stack (_http_request),
# which keeps the window painting while it waits. They are rare -- a refresh
# happens roughly once an hour -- and this bounds how long one may take.
_HTTP_TIMEOUT_S = 20
# True while access_token() is renewing the session (see there).
_refresh_in_progress = False
# The user has to type credentials (and possibly do MFA) in the login window.
_LOGIN_TIMEOUT_S = 15 * 60
_LOGIN_POLL_MS = 500


class OAuthError(Exception):
    """A step of the OAuth flow failed."""

    def __init__(self, message, error_code=None):
        super().__init__(message)
        self.error_code = error_code


# --------------------------------------------------------------------------
# Protocol helpers
# --------------------------------------------------------------------------
def _b64url(raw: bytes) -> str:
    """Base64url without padding, as the OAuth specs use it."""
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def client_id() -> str:
    """Returns the configured OAuth client id."""
    setting = Settings.getInstance().settings[Settings.CLIENT_ID]
    return setting.value or setting.default


def api_base_url() -> str:
    """Returns the Street Smart API base URL (the directory of the API js)."""
    setting = Settings.getInstance().settings[Settings.STREETSMART_LOCATION]
    url = setting.value or setting.default
    return url.rsplit("/", 1)[0]


def redirect_uri() -> str:
    """Returns the OAuth redirect target.

    Derived from the configured API location so it follows an API version
    bump: the registered redirect URIs are the pages under the API base, and
    ``login.html`` is the one the API's own popup flow uses.
    """
    return api_base_url() + "/login.html"


def build_authorization_url(state, code_challenge, redirect, oauth_client_id):
    """Returns the authorization endpoint URL for an interactive login."""
    query = urllib.parse.urlencode({
        "client_id": oauth_client_id,
        "redirect_uri": redirect,
        "response_type": "code",
        "scope": SCOPE,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    })
    return "{}?{}".format(AUTHORIZE_ENDPOINT, query)


class _TransportError(OSError):
    """The server could not be reached (no HTTP status came back)."""


def _http_request(url, headers, post_data=None):
    """Performs one HTTP request through QGIS's network stack.

    Returns ``(status, body_bytes)`` for every answer the server gave,
    including 4xx/5xx. Raises _TransportError when there was no answer.

    QgsBlockingNetworkRequest instead of urllib: it uses QGIS's proxy
    settings (including authenticated proxies), its SSL configuration and any
    custom/company CA certificates configured in QGIS. urllib saw none of
    those, so signing in could fail behind a corporate proxy or SSL
    inspection while every map layer worked. On the GUI thread it also keeps
    QGIS repainting while it waits instead of freezing the window.
    """
    request = QNetworkRequest(QUrl(url))
    for name, value in headers.items():
        request.setRawHeader(name.encode("ascii"), value.encode("utf-8"))
    # Tokens and account data must never land in QGIS's on-disk network
    # cache, nor be answered from it.
    request.setAttribute(QNetworkRequest.Attribute.CacheLoadControlAttribute,
                         QNetworkRequest.CacheLoadControl.AlwaysNetwork)
    request.setAttribute(QNetworkRequest.Attribute.CacheSaveControlAttribute,
                         False)
    request.setTransferTimeout(_HTTP_TIMEOUT_S * 1000)

    blocking = QgsBlockingNetworkRequest()
    if post_data is None:
        error = blocking.get(request, True)
    else:
        error = blocking.post(request, QByteArray(post_data), True)
    reply = blocking.reply()
    status = reply.attribute(
        QNetworkRequest.Attribute.HttpStatusCodeAttribute)
    body = bytes(reply.content())
    if error == QgsBlockingNetworkRequest.ErrorCode.NoError or status:
        return int(status or 0), body
    raise _TransportError(blocking.errorMessage() or "no response")


def _post_form(url, fields):
    """POSTs a form and returns the parsed JSON response.

    :raises OAuthError: on transport failure or an OAuth error response.
    """
    data = urllib.parse.urlencode(fields).encode("utf-8")
    host = urllib.parse.urlparse(url).netloc
    try:
        status, body = _http_request(
            url, {"Content-Type": "application/x-www-form-urlencoded",
                  "Accept": "application/json"}, post_data=data)
    except _TransportError as exc:
        raise OAuthError("Could not reach {}: {}".format(host, exc)) from exc

    text = body.decode("utf-8", "replace")
    if 200 <= status < 300:
        try:
            return json.loads(text)
        except ValueError as exc:
            raise OAuthError("{} sent an unreadable answer".format(host)) \
                from exc
    try:
        error = json.loads(text).get("error", text)
    except (ValueError, AttributeError):
        error = text or "HTTP {}".format(status)
    raise OAuthError("{} rejected the request: {}".format(host, error),
                     error_code=error if isinstance(error, str) else None)


def exchange_code(code, code_verifier, redirect, oauth_client_id):
    """Exchanges an authorization code for tokens (PKCE, no client secret)."""
    return _post_form(TOKEN_ENDPOINT, {
        "grant_type": "authorization_code",
        "client_id": oauth_client_id,
        "code": code,
        "redirect_uri": redirect,
        "code_verifier": code_verifier,
    })


def refresh_tokens(refresh_token, oauth_client_id):
    """Exchanges a refresh token for a new token set."""
    return _post_form(TOKEN_ENDPOINT, {
        "grant_type": "refresh_token",
        "client_id": oauth_client_id,
        "refresh_token": refresh_token,
    })


def fetch_userinfo(access_token):
    """Returns the userinfo claims for an access token, or {} on failure."""
    try:
        status, body = _http_request(
            USERINFO_ENDPOINT, {"Authorization": "Bearer " + access_token,
                                "Accept": "application/json"})
        if not 200 <= status < 300:
            raise ValueError("HTTP {}".format(status))
        payload = json.loads(body.decode("utf-8"))
        return payload if isinstance(payload, dict) else {}
    except (OSError, ValueError):
        logger.exception("Could not read the userinfo endpoint")
        return {}


def configuration_url():
    """Returns the Street Smart configuration service URL, without a slash."""
    setting = Settings.getInstance().settings[Settings.CONFIGURATION_URL]
    return (setting.value or setting.default).rstrip("/")


def fetch_streetsmart_account(access_token):
    """Asks the Street Smart configuration service who a token belongs to.

    The API refuses any session whose profile lacks the Cyclomedia account id
    claim -- and which of the identity server's three token payloads carries
    that claim is per-client server-side configuration, so it can be in none
    of them. This is the same endpoint (and the same POST) the API itself uses
    to resolve the account behind a bearer token, so it is the authority.

    Returns the raw JSON, or {} when it cannot be read.
    """
    url = configuration_url() + "/userinfo/"
    try:
        status, body = _http_request(
            url, {"Authorization": "Bearer " + access_token,
                  "Accept": "application/json"}, post_data=b"")
        if not 200 <= status < 300:
            raise ValueError("HTTP {}".format(status))
        payload = json.loads(body.decode("utf-8"))
        return payload if isinstance(payload, dict) else {}
    except (OSError, ValueError):
        logger.exception("Could not read %s", url)
        return {}


def account_claims(payload):
    """Extracts the Cyclomedia account/user id claims from that answer.

    The field names are not documented anywhere the plugin can see, so this
    matches on shape rather than on an exact key, one level deep.
    """
    claims = {}

    def collect(mapping):
        for key, value in mapping.items():
            if isinstance(value, dict):
                collect(value)
                continue
            flat = str(key).lower().replace("_", "").replace("-", "")
            if flat in ("accountid", "account") and value not in (None, ""):
                claims.setdefault(ACCOUNT_ID_CLAIM, value)
            elif flat in ("userid",) and value not in (None, ""):
                claims.setdefault(USER_ID_CLAIM, value)

    if isinstance(payload, dict):
        collect(payload)
    return claims


def jwt_claims(token):
    """Returns the claims of a JWT without verifying its signature.

    Only used to build the profile of the injected oidc user and to show who
    is signed in; nothing is authorised on the strength of these claims -- the
    services validate the token themselves.
    """
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload).decode("utf-8"))
    except (AttributeError, IndexError, ValueError, TypeError):
        return {}


def build_profile(id_token, userinfo, access_token_jwt=None):
    """Merges the claims about the signed-in user into one profile.

    oidc-client builds its profile from the id_token plus (loadUserInfo) the
    userinfo endpoint, and that profile is what the Street Smart API gates on:
    it refuses an account whose profile has no ``…/claims/accountid``.

    The access token is merged in as well. It is a JWT from the same issuer
    about the same user, and which of the three carries a given user claim is
    a per-client server-side configuration -- the account id can perfectly
    well be in the access token only, and then the API would refuse a session
    that is in fact perfectly valid.
    """
    profile = {}
    for source in (jwt_claims(access_token_jwt), jwt_claims(id_token)):
        profile.update({key: value for key, value in source.items()
                        if key not in _PROTOCOL_CLAIMS})
    profile.update(userinfo or {})
    return profile


# --------------------------------------------------------------------------
# Token store (QgsSettings, through the plugin's Settings singleton)
# --------------------------------------------------------------------------
def _read(key):
    return Settings.getInstance().settings[key].value


def _write(values):
    """Persists a dict of setting key -> value."""
    settings = Settings.getInstance()
    for key, value in values.items():
        settings.update_setting(key, value)
    settings.save()


def store_token_response(tokens, profile=None, keep_refresh_token=True):
    """Persists a token endpoint response.

    ``expires_at`` is stored as an absolute epoch second, because the
    ``expires_in`` of a response is meaningless once it has been written down.
    A response that omits ``refresh_token`` keeps the stored one (a refresh
    without rotation), which is what oidc-client does too -- except after a
    fresh login (``keep_refresh_token=False``): a refresh token from an
    earlier session must not make a login without Offline Access look like
    one with it.
    """
    access_token = tokens.get("access_token")
    if not access_token:
        raise OAuthError("The identity server returned no access token")
    refresh_token = tokens.get("refresh_token")
    if not refresh_token and keep_refresh_token:
        refresh_token = _read(Settings.OAUTH_REFRESH_TOKEN)
    id_token = tokens.get("id_token") or _read(Settings.OAUTH_ID_TOKEN)
    try:
        expires_at = int(time.time()) + int(tokens.get("expires_in", 3600))
    except (TypeError, ValueError):
        expires_at = int(time.time()) + 3600

    if profile is None:
        profile = stored_profile()

    register_secret(access_token)
    if refresh_token:
        register_secret(refresh_token)

    _write({
        Settings.OAUTH_ACCESS_TOKEN: access_token,
        Settings.OAUTH_REFRESH_TOKEN: refresh_token,
        Settings.OAUTH_ID_TOKEN: id_token,
        Settings.OAUTH_EXPIRES_AT: str(expires_at),
        Settings.OAUTH_SCOPE: tokens.get("scope") or SCOPE,
        Settings.OAUTH_SESSION_STATE: tokens.get("session_state"),
        Settings.OAUTH_PROFILE: json.dumps(profile or {}),
    })
    cache_network_session()
    logger.info("OAuth tokens stored, valid for %s seconds",
                expires_at - int(time.time()))


def store_oidc_user(user_json):
    """Persists a token set the viewer's oidc-client rotated.

    The viewer refreshes on its own schedule while it is open; without this
    write-back the refresh token kept here would be the spent one as soon as
    the viewer renewed (IdentityServer rotates refresh tokens), and the WFS
    layer would lose access an hour later.
    """
    try:
        user = json.loads(user_json)
    except (TypeError, ValueError):
        logger.warning("Ignoring malformed oauth user from the viewer")
        return
    if not isinstance(user, dict) or not user.get("access_token"):
        logger.warning("Ignoring oauth user without an access token")
        return
    expires_at = user.get("expires_at")
    tokens = {
        "access_token": user.get("access_token"),
        "refresh_token": user.get("refresh_token"),
        "id_token": user.get("id_token"),
        "scope": user.get("scope"),
        "session_state": user.get("session_state"),
        "expires_in": (int(expires_at) - int(time.time())
                       if expires_at else 3600),
    }
    store_token_response(tokens, user.get("profile") or stored_profile())
    logger.debug("Refreshed OAuth tokens taken over from the viewer")


def stored_profile():
    """Returns the stored OpenID profile claims."""
    raw = _read(Settings.OAUTH_PROFILE)
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return {}


def expires_at():
    """Returns the epoch second the access token expires, 0 if unknown."""
    try:
        return int(_read(Settings.OAUTH_EXPIRES_AT) or 0)
    except (TypeError, ValueError):
        return 0


def stored_access_token():
    """Returns the stored access token as it is, without refreshing it."""
    return _read(Settings.OAUTH_ACCESS_TOKEN)


def clear():
    """Forgets the OAuth session."""
    _write({
        Settings.OAUTH_ACCESS_TOKEN: None,
        Settings.OAUTH_REFRESH_TOKEN: None,
        Settings.OAUTH_ID_TOKEN: None,
        Settings.OAUTH_EXPIRES_AT: None,
        Settings.OAUTH_SCOPE: None,
        Settings.OAUTH_SESSION_STATE: None,
        Settings.OAUTH_PROFILE: None,
    })
    cache_network_session()
    logger.info("OAuth session cleared")


@log(logging.DEBUG, print_return=True)
def is_authenticated():
    """True if a usable OAuth session is stored.

    A refresh token counts: it can mint a new access token without user
    interaction. An expired access token with no refresh token does not.
    """
    if _read(Settings.OAUTH_REFRESH_TOKEN):
        return True
    return bool(_read(Settings.OAUTH_ACCESS_TOKEN)
                and expires_at() > time.time())


def has_offline_access():
    """True if the stored session can renew itself (it has a refresh token).

    False after a login where "Offline Access" was unticked on the identity
    server's consent page: that session expires within the hour.
    """
    return bool(_read(Settings.OAUTH_REFRESH_TOKEN))


def access_token(force_refresh=False):
    """Returns a valid access token, refreshing it when needed.

    Returns None when there is no session or the refresh was refused -- the
    caller then sends the user to the settings dialog to log in again.
    """
    token = _read(Settings.OAUTH_ACCESS_TOKEN)
    if token:
        register_secret(token)
    fresh_enough = expires_at() - time.time() > _REFRESH_MARGIN_S
    if token and fresh_enough and not force_refresh:
        return token

    refresh_token = _read(Settings.OAUTH_REFRESH_TOKEN)
    if not refresh_token:
        return token if fresh_enough else None

    global _refresh_in_progress  # pylint: disable=global-statement
    if _refresh_in_progress:
        # QGIS keeps running timers while the refresh request waits for its
        # answer, so a timer can call back in here mid-refresh. Never spend
        # the same refresh token twice: the identity server rotates it, and
        # the second use would be refused (and end the session).
        return token if fresh_enough else None
    _refresh_in_progress = True
    try:
        tokens = refresh_tokens(refresh_token, client_id())
        store_token_response(tokens)
        return tokens.get("access_token")
    except OAuthError as exc:
        logger.exception("Refreshing the OAuth access token failed")
        if not fresh_enough:
            # Only a definite protocol rejection proves the refresh token is
            # dead. A DNS failure, offline laptop, proxy outage or temporary
            # identity-server failure during QGIS startup must leave it stored
            # so the timer/viewer can retry later.
            if exc.error_code in {
                    "invalid_grant", "invalid_client", "unauthorized_client",
                    "unsupported_grant_type", "invalid_scope"}:
                clear()
            return None
        return token
    finally:
        _refresh_in_progress = False


def account_label():
    """Returns a human readable description of who is signed in."""
    profile = stored_profile()
    if not profile:
        return ""
    name = (profile.get("name") or profile.get("preferred_username")
            or profile.get("email") or profile.get("sub") or "")
    account = profile.get(ACCOUNT_ID_CLAIM)
    if isinstance(account, list):
        account = ", ".join(str(item) for item in account)
    if account:
        return "{} (account {})".format(name, account)
    return str(name)


# --------------------------------------------------------------------------
# Handing the session to the viewer
# --------------------------------------------------------------------------
def oidc_storage_key(oauth_client_id=None):
    """Returns the sessionStorage key oidc-client stores its user under.

    ``WebStorageStateStore`` prefixes keys with ``oidc.`` and ``UserManager``
    keys its user by authority and client id; the API leaves both at their
    defaults (verified by reading StreetSmartApi.js v25.7 and, on the v26.3
    bump, confirmed byte-identical in the oidc-client internals this module
    depends on: scope, the 8-claim filterProtocolClaims list, the accountid
    claim path, and the THIS_ACCOUNT_NO_ACCESS_TO_STREET_SMART string).
    """
    return "oidc.user:{}:{}".format(AUTHORITY,
                                    oauth_client_id or client_id())


def viewer_session():
    """Returns the oidc user to seed into the viewer page, or None.

    QGIS owns the stored refresh token while the viewer is closed. It hands
    that live token over unchanged; ``StreetSmartApi.init`` spends it during
    silent sign-in and the page immediately reports the rotated replacement
    through ``oauthuser``. Refreshing here as well would rotate twice on every
    viewer start and makes the handoff needlessly fragile.

    With no refresh token the API can still try its own silent sign-in against
    the identity provider's browser session cookie.
    """
    refresh_token = _read(Settings.OAUTH_REFRESH_TOKEN)
    if not refresh_token:
        logger.warning("No refresh token stored; the viewer will have to "
                       "sign in from the browser profile's session cookie")
        return None
    return _with_account_claim(oidc_user())


def _with_account_claim(user):
    """Fills in the account id claim if the stored profile has none.

    Repairs sessions stored before the account id was resolved at login (and
    any account whose tokens simply do not carry the claim): without it the
    API refuses the session and the viewer fails with "initApp action called
    when app is not logged in".
    """
    if not user or ACCOUNT_ID_CLAIM in (user.get("profile") or {}):
        return user
    claims = account_claims(fetch_streetsmart_account(user["access_token"]))
    if not claims:
        logger.warning("No account id for this session; the viewer will "
                       "refuse it. Log in again from the settings dialog.")
        return user
    profile = dict(user["profile"])
    profile.update(claims)
    _write({Settings.OAUTH_PROFILE: json.dumps(profile)})
    user["profile"] = profile
    logger.info("Account id resolved from the configuration service")
    return user


def oidc_user():
    """Returns the oidc-client user object for the stored session, or None.

    Seeding this into the viewer page's sessionStorage before
    ``StreetSmartApi.init`` turns the API's ``signinSilent`` into a plain
    refresh-token exchange -- no popup (which the OS-native webview host
    cannot do at all) and no dependency on a session cookie that the identity
    provider may not have made persistent. Field names and shape are
    oidc-client's ``User``; it reads them back with ``JSON.parse``.
    """
    token = stored_access_token()
    if not token:
        return None
    id_token = _read(Settings.OAUTH_ID_TOKEN)
    # Sessions stored by versions before the auth_time fix are missing claims
    # that oidc-client deliberately keeps and validates on refresh. Rebuild the
    # profile from the live token as well as the stored userinfo so upgrading
    # the plugin repairs such a session without forcing another login.
    profile = build_profile(id_token, stored_profile(), token)
    return {
        "id_token": id_token,
        "session_state": _read(Settings.OAUTH_SESSION_STATE),
        "access_token": token,
        "refresh_token": _read(Settings.OAUTH_REFRESH_TOKEN),
        "token_type": BEARER,
        "scope": _read(Settings.OAUTH_SCOPE) or SCOPE,
        "profile": profile,
        "expires_at": expires_at(),
    }


def authorization_header():
    """Returns the value for an Authorization header, or None."""
    token = access_token()
    return "Bearer " + token if token else None


# --------------------------------------------------------------------------
# Handing the session to the Atlas recording WFS layer
# --------------------------------------------------------------------------
# The WFS provider does NOT read `http-header:` parameters off the data source
# URI -- QgsWFSDataSourceURI parses authcfg, username and password and nothing
# else, so a bearer token cannot be put on the URI at all (checked against the
# 4.2 source; QgsAuthorizationSettings *would* apply headers, the WFS URI
# parser just never fills them in). The supported hook is a request
# preprocessor on QgsNetworkAccessManager, which is better anyway: the header
# is built per request, so a refreshed token needs no layer surgery, and no
# token is ever written into the project file.
#
# The preprocessor runs on whichever thread makes the request, so it may not
# touch QgsSettings; it reads these two module-level values, which the GUI
# thread keeps up to date via cache_network_session().
_bearer_header = None
_protected_origin = None
_preprocessor_id = None


def _url_origin(url):
    """Returns a normalized (scheme, host, port) tuple for a QUrl."""
    scheme = url.scheme().lower()
    port = url.port()
    if port < 0:
        if scheme == "https":
            port = 443
        elif scheme == "http":
            port = 80
    return scheme, url.host().lower(), port


def cache_network_session():
    """Recomputes what the request preprocessor needs. GUI thread only.

    OAuth: a bearer token. Username/password: HTTP Basic credentials. Both
    are added per request to the recording service only, so neither is ever
    written into the layer's data source -- and so never into a saved
    project file, where a username/password used to end up in plain text for
    anyone the project was shared with.
    """
    global _bearer_header, _protected_origin  # pylint: disable=global-statement
    settings = Settings.getInstance().settings
    if settings[Settings.USE_OAUTH].value:
        token = stored_access_token()
        _bearer_header = (("Bearer " + token).encode("ascii") if token
                          else None)
    else:
        username = settings[Settings.USERNAME].value
        password = settings[Settings.PASSWORD].value
        if username and password:
            credentials = "{}:{}".format(username, password).encode("utf-8")
            _bearer_header = b"Basic " + base64.b64encode(credentials)
        else:
            _bearer_header = None

    wfs = settings[Settings.RECORDING_WFS_LOCATION]
    url = QUrl(wfs.value or wfs.default)
    _protected_origin = _url_origin(url) if url.host() else None


def _add_bearer_token(request):
    """Adds the bearer token to requests for the recording service.

    Scoped to the configured recording WFS origin: this runs for every
    network request QGIS makes, and an access token must not be handed to
    whatever other server a project happens to reference.

    The path deliberately is not part of the boundary. A WFS capabilities
    document can advertise different same-origin URLs for GetCapabilities,
    DescribeFeatureType and GetFeature, and QGIS follows those DCP endpoints.
    Limiting the token to the configured path authenticates discovery but
    silently drops it from the schema/feature requests which actually build
    and populate the layer.
    """
    header = _bearer_header
    origin = _protected_origin
    if not header or not origin:
        return
    # A request that already carries its own credentials keeps them. The
    # plugin's own calls to the configuration service (same server as the
    # recording WFS) go through QGIS's network stack and send the token they
    # were given -- during a login that is the brand-new one, which the stale
    # cached header must not replace.
    if request.hasRawHeader(b"Authorization"):
        return
    url = request.url()
    if _url_origin(url) != origin:
        return
    request.setRawHeader(b"Authorization", header)


def install_network_authentication():
    """Installs the request preprocessor. Idempotent."""
    global _preprocessor_id  # pylint: disable=global-statement
    cache_network_session()
    if _preprocessor_id is not None:
        return
    _preprocessor_id = QgsNetworkAccessManager.setRequestPreprocessor(
        _add_bearer_token)
    logger.debug("OAuth request preprocessor installed")


def remove_network_authentication():
    """Removes the request preprocessor again (plugin unload)."""
    global _preprocessor_id  # pylint: disable=global-statement
    if _preprocessor_id is None:
        return
    try:
        QgsNetworkAccessManager.removeRequestPreprocessor(_preprocessor_id)
    except (RuntimeError, ValueError):
        logger.debug("Request preprocessor was already gone")
    _preprocessor_id = None


# --------------------------------------------------------------------------
# The interactive login
# --------------------------------------------------------------------------
class LoginRunner(QObject):
    """Runs an interactive OAuth login and stores the resulting tokens.

    The window itself lives in a subprocess (oauth_login.py) on the same
    browser engine as the panorama viewer: QGIS's own Python has no usable
    browser on every platform (macOS ships no QtWebEngine), and the redirect
    URI is a Cyclomedia-hosted page, so the authorization code can only be
    read by watching where the window navigates.

    Everything after the code -- the PKCE verifier, the token exchange, the
    tokens themselves -- stays in this process. The subprocess only ever sees
    the authorization code, which is single-use and worthless without the
    verifier.
    """

    finished = pyqtSignal(bool, str)

    def __init__(self, viewer_host, python_spec=None, proxy_args=None,
                 parent=None):
        super().__init__(parent)
        self._host = viewer_host
        self._python_spec = python_spec
        self._proxy_args = list(proxy_args or [])
        self._state = None
        self._verifier = None
        self._redirect = None
        self._result_path = None
        self._process = None
        self._deadline = 0
        self._timer = None

    def start(self):
        """Opens the login window. The result arrives on ``finished``."""
        verifier = _b64url(secrets.token_bytes(32))
        challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
        self._verifier = verifier
        self._state = _b64url(secrets.token_bytes(16))
        self._redirect = redirect_uri()
        oauth_client_id = client_id()
        if not oauth_client_id:
            self.finished.emit(False, "No OAuth client id is configured.")
            return

        url = build_authorization_url(self._state, challenge, self._redirect,
                                      oauth_client_id)
        handle, self._result_path = tempfile.mkstemp(prefix="streetsmart_oauth_",
                                                     suffix=".json")
        os.close(handle)
        logger.info("Starting the OAuth login window (host: %s)", self._host)
        try:
            self._process = start_python_script(
                "oauth_login.py",
                [self._host, url, self._redirect, self._result_path]
                + self._proxy_args,
                True, python_spec=self._python_spec)
        except (OSError, RuntimeError) as exc:
            self._cleanup()
            self.finished.emit(
                False, "Could not start the login window: {}".format(exc))
            return

        self._deadline = time.time() + _LOGIN_TIMEOUT_S
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._poll)
        self._timer.start(_LOGIN_POLL_MS)

    def _poll(self):
        """Waits for the login window to publish its result."""
        result = self._read_result()
        if result is None:
            if time.time() > self._deadline:
                self._terminate_process()
                self._finish(False, "The login timed out.")
                return
            if self._process is None or self._process.poll() is None:
                return  # still waiting for the user
            # The window is gone. Read once more before concluding the user
            # closed it: the result is written just before the process exits,
            # so it can land between the two reads.
            result = self._read_result()
            if result is None:
                # A user who closes the window gets a "cancelled" result file,
                # so reaching here means the window never got that far. A
                # non-zero exit is a crash -- report it instead of staying
                # silent, which is indistinguishable from a cancelled login
                # and left a macOS launcher failure completely unobservable.
                code = self._process.returncode
                if code:
                    self._finish(False, self._startup_failure(code))
                else:
                    self._finish(False, "")
                return

        self._stop_polling()
        self._complete(result)

    @staticmethod
    def _startup_failure(returncode):
        """Explains a login window that died before showing anything.

        The child's captured output is the only evidence, and when the process
        is killed at exec (a macOS launcher rejected by code signing, say) even
        that holds nothing but the banner -- so name the log either way.
        """
        path = child_output_log_path("oauth_login")
        detail = ""
        try:
            with open(path, "r", errors="replace") as handle:
                lines = [line.strip() for line in handle if line.strip()
                         and not line.startswith("===")]
            detail = " ".join(lines[-3:])[:400]
        except OSError:
            pass
        logger.error("The login window exited with %s before reporting a "
                     "result; see %s", returncode, path)
        message = ("The login window closed unexpectedly (exit code {}). "
                   "See {}".format(returncode, path))
        if detail:
            message += "\n\n" + detail
        return message

    def _read_result(self):
        """Returns the result dict the login window wrote, or None."""
        try:
            if not os.path.getsize(self._result_path):
                return None
            with open(self._result_path, "r") as handle:
                return json.load(handle)
        except (OSError, ValueError):
            return None

    def _complete(self, result):
        """Turns the login window's result into a stored session."""
        try:
            if result.get("status") == "cancelled":
                self._finish(False, "")
                return
            if result.get("status") != "ok":
                self._finish(False, result.get("error")
                             or "The login did not complete.")
                return
            if result.get("state") != self._state:
                # Not a replay we can act on: refuse rather than exchange a
                # code that came back with a state we did not issue.
                self._finish(False, "The login response did not match the "
                                    "request (state mismatch).")
                return

            tokens = exchange_code(result.get("code"), self._verifier,
                                   self._redirect, client_id())
            access = tokens.get("access_token")
            profile = build_profile(tokens.get("id_token"),
                                    fetch_userinfo(access), access)
            if ACCOUNT_ID_CLAIM not in profile:
                # Without it the viewer's API call refuses the session with
                # THIS_ACCOUNT_NO_ACCESS_TO_STREET_SMART, swallows the reason
                # and dies later with "initApp action called when app is not
                # logged in" (reproduced in port_verify/oauth_api_signin_test).
                logger.info("No account id claim in the tokens; asking the "
                            "Street Smart configuration service")
                profile.update(account_claims(
                    fetch_streetsmart_account(access)))
            store_token_response(tokens, profile, keep_refresh_token=False)
            if not tokens.get("refresh_token"):
                # The user unticked "Offline Access" on the identity server's
                # consent page. The session then ends with this access token
                # (about an hour) and cannot survive a QGIS restart; the
                # settings dialog tells the user (has_offline_access()).
                logger.warning("Login without a refresh token: Offline "
                               "Access was not granted")
            if ACCOUNT_ID_CLAIM not in profile:
                logger.warning(
                    "Could not establish the Cyclomedia account id for this "
                    "login (not in the id_token, the access token, userinfo "
                    "or the configuration service). The panorama viewer will "
                    "refuse the session. Claims seen: %s", sorted(profile))
        except OAuthError as exc:
            self._finish(False, str(exc))
            return
        except Exception as exc:  # pylint: disable=broad-except
            logger.exception("Unexpected failure completing the OAuth login")
            self._finish(False, str(exc))
            return

        self._finish(True, account_label())

    def _finish(self, success, message):
        self._cleanup()
        self.finished.emit(success, message)

    def _stop_polling(self):
        if self._timer is not None:
            self._timer.stop()
            self._timer = None

    def _terminate_process(self):
        if self._process is not None and self._process.poll() is None:
            try:
                self._process.terminate()
            except OSError:
                logger.debug("Could not terminate the login window")

    def _cleanup(self):
        self._stop_polling()
        self._verifier = None
        if self._result_path:
            try:
                os.remove(self._result_path)
            except OSError:
                pass
            self._result_path = None

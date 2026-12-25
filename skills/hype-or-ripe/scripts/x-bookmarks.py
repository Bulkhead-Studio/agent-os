#!/usr/bin/env python3
"""Least-privilege, stdlib-only X Bookmarks CLI (OAuth 2.0 PKCE + safe refresh).

Supports Tier 1 read-only (`bookmark.read`) and opt-in Tier 2 append-only folder
tagging (`bookmark.write`), with TTY-only PKCE setup, `O_NOFOLLOW` + non-repo token
checks, `flock`-serialized 2h refresh rotation, redirect/proxy blocking, and `--self-test`.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import fcntl
import getpass
import hashlib
import http.server
import io
import json
import os
import pathlib
import re
import secrets
import stat
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from typing import Any

API_BASE = "https://api.x.com"
AUTHORIZE_URL = "https://x.com/i/oauth2/authorize"
TOKEN_URL = "https://api.x.com/2/oauth2/token"
DEFAULT_TOKEN_PATH = "~/.config/hype-or-ripe/x-oauth-token.json"

SCOPES_READONLY = ("tweet.read", "users.read", "bookmark.read", "offline.access")
SCOPES_FOLDERS = ("tweet.read", "users.read", "bookmark.read", "bookmark.write", "offline.access")
ALLOWED_SCOPES = frozenset(SCOPES_FOLDERS)
FORBIDDEN_SCOPES = frozenset(
    {
        "tweet.write",
        "dm.read",
        "dm.write",
        "follows.write",
        "like.write",
        "block.write",
        "mute.write",
        "list.write",
        "users.email",
        "space.read",
    }
)

ID_RE = re.compile(r"\A[0-9]{1,19}\Z")
BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
REDACT_MARKER = "[x-bookmarks:redacted]"
REFRESH_SKEW_SECONDS = 120
BULK_CHUNK_SIZE = 25
MAX_TAG_IDS_PER_CALL = 100
HTTP_TIMEOUT = 30
MAX_RESPONSE_BYTES = 8 * 1024 * 1024


class _SingleUseOption(argparse.Action):
    """Reject repeated flags so a broker wrapper's --token-file cannot be overridden."""

    def __call__(self, parser, namespace, values, option_string=None):  # type: ignore[override]
        seen_attr = f"_seen_{self.dest}"
        if getattr(namespace, seen_attr, False):
            parser.error(f"{option_string} may only be specified once")
        setattr(namespace, seen_attr, True)
        setattr(namespace, self.dest, values)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Block all HTTP redirects so Authorization headers never leak off-origin."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            f"redirect blocked by security policy ({code})",
            headers,
            fp,
        )


def _opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler())


def redact_secrets(text: str, secrets_list: list[str]) -> str:
    out = BEARER_RE.sub(f"Bearer {REDACT_MARKER}", text)
    candidates: list[str] = []
    for raw in secrets_list:
        if not raw:
            continue
        candidates.append(raw)
        esc = json.dumps(raw, ensure_ascii=True)[1:-1]
        if esc != raw:
            candidates.append(esc)
        url_enc = urllib.parse.quote(raw, safe="")
        if url_enc != raw:
            candidates.append(url_enc)
    for tok in sorted(set(candidates), key=len, reverse=True):
        out = out.replace(tok, REDACT_MARKER)
    return out


def _assert_not_in_git_repo(path: pathlib.Path) -> None:
    cur = path.parent.resolve()
    for candidate in (cur, *cur.parents):
        if (candidate / ".git").exists():
            raise ValueError(f"refusing token path inside Git repository ({candidate}); keep tokens outside Git")


def _resolve_token_path(raw_path: str) -> pathlib.Path:
    p = pathlib.Path(os.path.expanduser(raw_path))
    if p.is_symlink():
        raise OSError("refusing symlink token file")
    _assert_not_in_git_repo(p)
    return p.parent.resolve() / p.name


def _ensure_parent_dir(parent: pathlib.Path) -> None:
    if not parent.exists():
        parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        os.chmod(str(parent), 0o700)


def _lock_path_for(token_path: pathlib.Path) -> pathlib.Path:
    return token_path.parent / f".{token_path.name}.lock"


def _open_nofollow_read(path: pathlib.Path) -> str:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError("token path is not a regular file")
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            fd = -1
            return fh.read()
    finally:
        if fd >= 0:
            os.close(fd)


def _open_lock(path: pathlib.Path) -> int:
    _ensure_parent_dir(path.parent)
    if path.is_symlink():
        raise OSError("refusing symlink lock file")
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(path), flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        return fd
    except Exception:
        os.close(fd)
        raise


def _atomic_write_json(path: pathlib.Path, data: dict[str, Any]) -> None:
    _ensure_parent_dir(path.parent)
    if path.is_symlink():
        raise OSError("refusing symlink token file")
    payload = (json.dumps(data, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd, tmp_path = tempfile.mkstemp(prefix=".x-oauth-token.", dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fd = -1
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, str(path))
    finally:
        if fd >= 0:
            os.close(fd)
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def validate_token_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(bundle, dict):
        raise ValueError("token file must contain a JSON object")
    for req in ("client_id", "access_token", "user_id"):
        val = bundle.get(req)
        if not isinstance(val, str) or not val.strip():
            raise ValueError(f"token bundle missing '{req}'")
    if not ID_RE.match(bundle["user_id"]):
        raise ValueError("token bundle contains invalid user_id")
    raw_scopes = bundle.get("scopes") or []
    if isinstance(raw_scopes, str):
        scopes = [s for s in raw_scopes.split() if s]
    elif isinstance(raw_scopes, list):
        scopes = [str(s).strip() for s in raw_scopes if str(s).strip()]
    else:
        raise ValueError("token bundle has malformed scopes")
    bad = sorted(set(scopes) & FORBIDDEN_SCOPES)
    if bad:
        raise ValueError(f"refusing over-privileged token scopes: {', '.join(bad)}")
    unknown = sorted(set(scopes) - ALLOWED_SCOPES)
    if unknown:
        raise ValueError(f"refusing unrecognized token scopes: {', '.join(unknown)}")
    bundle["scopes"] = scopes
    return bundle


def load_token_bundle(path: pathlib.Path) -> dict[str, Any] | None:
    if not os.path.lexists(str(path)):
        return None
    return validate_token_bundle(json.loads(_open_nofollow_read(path)))


def _token_secrets(bundle: dict[str, Any] | None) -> list[str]:
    if not bundle:
        return []
    return [str(bundle.get("access_token") or ""), str(bundle.get("refresh_token") or "")]


def _refresh_access_token(bundle: dict[str, Any]) -> dict[str, Any]:
    refresh_token = str(bundle.get("refresh_token") or "").strip()
    if not refresh_token:
        raise RuntimeError("access token expired and no refresh_token stored; re-run 'x-bookmarks.py auth'")
    form = urllib.parse.urlencode(
        {"grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": bundle["client_id"]}
    ).encode("utf-8")
    req = urllib.request.Request(
        TOKEN_URL,
        data=form,
        method="POST",
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "User-Agent": "agent-os-x-bookmarks/1.0",
        },
    )
    try:
        with _opener().open(req, timeout=HTTP_TIMEOUT) as resp:
            raw = resp.read(MAX_RESPONSE_BYTES).decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(4096).decode("utf-8", errors="replace") if exc.fp else ""
            detail = body.strip() or str(exc.reason or "")
        finally:
            exc.close()
        safe = redact_secrets(detail, _token_secrets(bundle))
        raise RuntimeError(f"OAuth token refresh failed (HTTP {exc.code}): {safe[:300]}") from None
    except urllib.error.URLError as exc:
        safe = redact_secrets(str(exc.reason), _token_secrets(bundle))
        raise RuntimeError(f"OAuth token refresh network error: {safe[:300]}") from None

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        safe = redact_secrets(str(exc), _token_secrets(bundle))
        raise RuntimeError(f"OAuth token refresh returned invalid JSON: {safe[:200]}") from None

    new_access = str(payload.get("access_token") or "").strip()
    if not new_access:
        raise RuntimeError("OAuth token refresh response missing access_token")
    new_refresh = str(payload.get("refresh_token") or refresh_token).strip()
    expires_in = int(payload.get("expires_in") or 7200)
    scope_str = str(payload.get("scope") or "").strip()
    scopes = [s for s in scope_str.split() if s] if scope_str else list(bundle.get("scopes") or [])

    updated = dict(bundle)
    updated["access_token"] = new_access
    updated["refresh_token"] = new_refresh
    updated["expires_at"] = int(time.time()) + max(60, expires_in)
    updated["scopes"] = scopes
    updated["refreshed_at"] = int(time.time())
    return validate_token_bundle(updated)


def ensure_fresh_token(token_path: pathlib.Path, force_refresh: bool = False, previous_access: str = "") -> dict[str, Any]:
    lock_fd = _open_lock(_lock_path_for(token_path))
    try:
        bundle = load_token_bundle(token_path)
        if bundle is None:
            raise FileNotFoundError(
                f"X Bookmarks token not found at {token_path}; run 'x-bookmarks.py auth' in your own Terminal"
            )
        now = time.time()
        expires_at = float(bundle.get("expires_at") or 0)
        already_rotated = bool(previous_access and bundle["access_token"] != previous_access)
        needs_refresh = (force_refresh and not already_rotated) or (
            expires_at > 0 and expires_at - now < REFRESH_SKEW_SECONDS
        )
        if needs_refresh:
            bundle = _refresh_access_token(bundle)
            _atomic_write_json(token_path, bundle)
        return bundle
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)


def api_request(
    token_path: pathlib.Path,
    method: str,
    path: str,
    *,
    query: dict[str, str] | None = None,
    json_body: dict[str, Any] | None = None,
    extra_headers: dict[str, str] | None = None,
    bundle: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if method not in ("GET", "POST"):
        raise ValueError(f"HTTP method not allowed by security policy: {method}")
    if not path.startswith("/2/users/") or ".." in path or "//" in path:
        raise ValueError(f"path outside bookmark allow-list: {path}")
    url = API_BASE + path
    if query:
        url = f"{url}?{urllib.parse.urlencode(query)}"

    active = bundle if bundle is not None else ensure_fresh_token(token_path, force_refresh=False)
    for attempt in range(2):
        headers = {
            "Authorization": f"Bearer {active['access_token']}",
            "Accept": "application/json",
            "User-Agent": "agent-os-x-bookmarks/1.0",
        }
        data_bytes: bytes | None = None
        if json_body is not None:
            headers["Content-Type"] = "application/json"
            data_bytes = json.dumps(json_body, separators=(",", ":")).encode("utf-8")
        if extra_headers:
            headers.update(extra_headers)
        req = urllib.request.Request(url, data=data_bytes, method=method, headers=headers)
        try:
            with _opener().open(req, timeout=HTTP_TIMEOUT) as resp:
                raw = resp.read(MAX_RESPONSE_BYTES).decode("utf-8", errors="replace")
                try:
                    return (json.loads(raw) if raw.strip() else {}), active
                except json.JSONDecodeError as exc:
                    safe = redact_secrets(str(exc), _token_secrets(active))
                    raise RuntimeError(f"X API {method} {path} returned invalid JSON: {safe[:200]}") from None
        except urllib.error.HTTPError as exc:
            if exc.code == 401 and attempt == 0:
                exc.close()
                active = ensure_fresh_token(token_path, force_refresh=True, previous_access=active["access_token"])
                continue
            try:
                body = exc.read(4096).decode("utf-8", errors="replace") if exc.fp else ""
                detail = body.strip() or str(exc.reason or "")
            finally:
                exc.close()
            safe = redact_secrets(detail, _token_secrets(active))
            raise RuntimeError(f"X API {method} {path} failed (HTTP {exc.code}): {safe[:400]}") from None
        except urllib.error.URLError as exc:
            safe = redact_secrets(str(exc.reason), _token_secrets(active))
            raise RuntimeError(f"X API network error: {safe[:300]}") from None
    raise RuntimeError("X API request failed after token refresh retry")


def _extract_article_title(post: dict[str, Any]) -> str:
    raw = post.get("article_title")
    if isinstance(raw, dict):
        title = raw.get("title") or raw.get("text")
        if title:
            return str(title)
    elif isinstance(raw, str) and raw.strip():
        return raw.strip()
    article = post.get("article")
    if isinstance(article, dict) and article.get("title"):
        return str(article["title"])
    return ""


def _normalize_bookmark(post: dict[str, Any], users_by_id: dict[str, dict[str, Any]]) -> dict[str, Any]:
    pid = str(post.get("id") or "")
    author_id = str(post.get("author_id") or "")
    author = users_by_id.get(author_id, {})
    username = str(author.get("username") or post.get("username") or "")
    name = str(author.get("name") or "")

    note = post.get("note_tweet") or post.get("note_post")
    if isinstance(note, dict) and note.get("text"):
        text = str(note["text"])
        note_urls = (note.get("entities") or {}).get("urls") or []
    else:
        text = str(post.get("text") or "")
        note_urls = []

    raw_urls = list((post.get("entities") or {}).get("urls") or []) + list(note_urls)
    expanded_urls: list[str] = []
    seen: set[str] = set()
    for u in raw_urls:
        if not isinstance(u, dict):
            continue
        candidate = str(u.get("unwound_url") or u.get("expanded_url") or u.get("url") or "").strip()
        if candidate and candidate not in seen:
            seen.add(candidate)
            expanded_urls.append(candidate)

    refs_raw = post.get("referenced_tweets") or post.get("referenced_posts") or []
    refs = [
        {"type": str(r.get("type") or ""), "id": str(r.get("id") or "")}
        for r in refs_raw
        if isinstance(r, dict) and r.get("id")
    ]
    url = f"https://x.com/{username}/status/{pid}" if username and pid else f"https://x.com/i/status/{pid}"

    return {
        "id": pid,
        "url": url,
        "created_at": str(post.get("created_at") or ""),
        "author_id": author_id,
        "author_username": username,
        "author_name": name,
        "text": text,
        "expanded_urls": expanded_urls,
        "referenced_posts": refs,
        "article_title": _extract_article_title(post),
        "public_metrics": post.get("public_metrics") or {},
    }


def _pkce_pair() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(64)).rstrip(b"=").decode("ascii")
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _extract_code_from_redirect(redirect_url: str, expected_state: str) -> str:
    parsed = urllib.parse.urlparse(redirect_url.strip())
    qs = urllib.parse.parse_qs(parsed.query)
    if qs.get("error"):
        raise RuntimeError(f"OAuth error: {qs['error'][0]}")
    if not secrets.compare_digest(qs.get("state", [""])[0], expected_state):
        raise RuntimeError("OAuth state mismatch")
    code = qs.get("code", [""])[0].strip()
    if not code:
        raise RuntimeError("redirect URL missing 'code' query parameter")
    return code


def cmd_auth(token_path: pathlib.Path, with_folders: bool, port: int, headless: bool) -> dict[str, Any]:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise PermissionError("interactive TTY required; run 'x-bookmarks.py auth' in your own Terminal, never via an agent")
    if not (1024 <= port <= 65535):
        raise ValueError("--port must be in 1024..65535")

    scopes = SCOPES_FOLDERS if with_folders else SCOPES_READONLY
    redirect_uri = f"http://127.0.0.1:{port}/callback"
    expected_host = f"127.0.0.1:{port}"
    print("Hype or Ripe — Least-Privilege X OAuth 2.0 PKCE Setup", file=sys.stderr)
    print(f"  Callback URI (must match X Developer Console Native App): {redirect_uri}", file=sys.stderr)
    print(f"  Scopes: {' '.join(scopes)}", file=sys.stderr)
    client_id = getpass.getpass("Paste X App OAuth 2.0 Client ID (hidden): ").strip()
    if not client_id:
        raise ValueError("empty Client ID")

    live_secrets: list[str] = []
    try:
        verifier, challenge = _pkce_pair()
        live_secrets.append(verifier)
        state = secrets.token_urlsafe(24)
        auth_url = f"{AUTHORIZE_URL}?" + urllib.parse.urlencode(
            {
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "scope": " ".join(scopes),
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            },
            quote_via=urllib.parse.quote,
        )

        if headless:
            print(f"\nOpen in browser:\n  {auth_url}\n", file=sys.stderr)
            redirect_full = getpass.getpass("Paste full callback URL (hidden): ")
            code = _extract_code_from_redirect(redirect_full, state)
        else:
            result: dict[str, str] = {}

            class CallbackHandler(http.server.BaseHTTPRequestHandler):
                timeout = 10.0

                def do_GET(self) -> None:  # noqa: N802
                    host = (self.headers.get("Host") or "").strip().lower()
                    if host != expected_host:
                        self.send_response(403)
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        return
                    parsed = urllib.parse.urlparse(self.path)
                    if parsed.path != "/callback":
                        self.send_response(404)
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        return
                    qs = urllib.parse.parse_qs(parsed.query)
                    if qs.get("error"):
                        result["error"] = qs["error"][0]
                    elif not secrets.compare_digest(qs.get("state", [""])[0], state):
                        result["error"] = "state_mismatch"
                    elif qs.get("code"):
                        result["code"] = qs["code"][0]
                    else:
                        result["error"] = "missing_code"
                    ok = "code" in result
                    body = (
                        b"<html><body><h2>Authorization complete.</h2><p>Return to your Terminal.</p></body></html>"
                        if ok
                        else b"<html><body><h2>Authorization failed.</h2><p>Check your Terminal.</p></body></html>"
                    )
                    self.send_response(200 if ok else 400)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Referrer-Policy", "no-referrer")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("X-Frame-Options", "DENY")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

                def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                    return

            srv = http.server.HTTPServer(("127.0.0.1", port), CallbackHandler)
            srv.timeout = 1.0
            print(f"\nOpening browser for X OAuth 2.0 PKCE...\nIf it does not open, visit:\n  {auth_url}\n", file=sys.stderr)
            try:
                webbrowser.open(auth_url)
            except Exception:  # noqa: BLE001
                pass
            deadline = time.time() + 180
            try:
                while not result and time.time() < deadline:
                    srv.handle_request()
            finally:
                srv.server_close()
            if "error" in result:
                raise RuntimeError(f"OAuth callback error: {result['error']}")
            if "code" not in result:
                raise RuntimeError("timed out waiting for loopback callback")
            code = result["code"]
        live_secrets.append(code)

        form = urllib.parse.urlencode(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": client_id,
                "code_verifier": verifier,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            TOKEN_URL,
            data=form,
            method="POST",
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
                "User-Agent": "agent-os-x-bookmarks/1.0",
            },
        )
        try:
            with _opener().open(req, timeout=HTTP_TIMEOUT) as resp:
                tok = json.loads(resp.read(MAX_RESPONSE_BYTES).decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read(4096).decode("utf-8", errors="replace") if exc.fp else ""
                detail = body.strip() or str(exc.reason or "")
            finally:
                exc.close()
            raise RuntimeError(f"OAuth code exchange failed (HTTP {exc.code}): {redact_secrets(detail, live_secrets)[:300]}") from None

        access_token = str(tok.get("access_token") or "").strip()
        refresh_token = str(tok.get("refresh_token") or "").strip()
        live_secrets.extend([access_token, refresh_token])
        if not access_token or not refresh_token:
            raise RuntimeError("token exchange missing access_token or refresh_token (verify offline.access scope)")

        me_req = urllib.request.Request(
            f"{API_BASE}/2/users/me",
            method="GET",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json",
                "User-Agent": "agent-os-x-bookmarks/1.0",
            },
        )
        try:
            with _opener().open(me_req, timeout=HTTP_TIMEOUT) as resp:
                me = (json.loads(resp.read(MAX_RESPONSE_BYTES).decode("utf-8")).get("data") or {})
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read(4096).decode("utf-8", errors="replace") if exc.fp else ""
                detail = body.strip() or str(exc.reason or "")
            finally:
                exc.close()
            raise RuntimeError(f"GET /2/users/me failed (HTTP {exc.code}): {redact_secrets(detail, live_secrets)[:300]}") from None

        uid = str(me.get("id") or "").strip()
        uname = str(me.get("username") or "").strip()
        granted = [s for s in str(tok.get("scope") or " ".join(scopes)).split() if s]
        unexpected = sorted(set(granted) - set(scopes))
        if unexpected:
            raise ValueError(f"refusing unrequested scopes granted by X: {', '.join(unexpected)}")

        bundle = validate_token_bundle(
            {
                "client_id": client_id,
                "user_id": uid,
                "username": uname,
                "access_token": access_token,
                "refresh_token": refresh_token,
                "scopes": granted,
                "expires_at": int(time.time()) + max(60, int(tok.get("expires_in") or 7200)),
                "created_at": int(time.time()),
            }
        )
        lock_fd = _open_lock(_lock_path_for(token_path))
        try:
            _atomic_write_json(token_path, bundle)
        finally:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            finally:
                os.close(lock_fd)

        return {
            "configured": True,
            "user_id": uid,
            "username": uname,
            "scopes": granted,
            "folders_enabled": "bookmark.write" in granted,
            "token_file": str(token_path),
        }
    except (ValueError, PermissionError):
        raise
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(redact_secrets(str(exc), live_secrets)) from None


def cmd_status(token_path: pathlib.Path) -> dict[str, Any]:
    bundle = load_token_bundle(token_path)
    if bundle is None:
        return {
            "configured": False,
            "folders_enabled": False,
            "scopes": [],
            "token_file": str(token_path),
            "hint": "Run 'python3 ~/.agents/skills/hype-or-ripe/scripts/x-bookmarks.py auth' in your own Terminal.",
        }
    expires_at = float(bundle.get("expires_at") or 0)
    scopes = list(bundle.get("scopes") or [])
    return {
        "configured": True,
        "user_id": bundle["user_id"],
        "username": str(bundle.get("username") or ""),
        "scopes": scopes,
        "folders_enabled": "bookmark.write" in scopes,
        "has_refresh_token": bool(bundle.get("refresh_token")),
        "expires_in_s": max(0, int(expires_at - time.time())) if expires_at else None,
        "token_file": str(token_path),
    }


def _parse_stop_ids(since_ids: list[str] | str) -> set[str]:
    items = [since_ids] if isinstance(since_ids, str) else list(since_ids)
    stop: set[str] = set()
    for raw in items:
        for tok in raw.split(","):
            t = tok.strip()
            if not t:
                continue
            if not ID_RE.match(t):
                raise ValueError(f"invalid --since-id {t!r} (must be 1-19 digits)")
            stop.add(t)
    return stop


def cmd_list(token_path: pathlib.Path, limit: int, since_ids: list[str] | str, max_pages: int) -> dict[str, Any]:
    stop_ids = _parse_stop_ids(since_ids)
    limit = max(1, min(limit, 100))
    max_pages = max(1, min(max_pages, 10))
    bundle = ensure_fresh_token(token_path, force_refresh=False)
    uid = bundle["user_id"]
    bookmarks: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_tokens: set[str] = set()
    stopped_at_since = False
    matched_since_id: str | None = None
    pagination_token: str | None = None

    for _ in range(max_pages):
        remaining = limit - len(bookmarks)
        if remaining <= 0:
            break
        query = {
            "max_results": str(max(1, min(remaining, 100))),
            "tweet.fields": "created_at,author_id,entities,note_tweet,public_metrics,referenced_tweets,article",
            "expansions": "author_id",
            "user.fields": "name,username",
        }
        if pagination_token:
            query["pagination_token"] = pagination_token
        payload, bundle = api_request(token_path, "GET", f"/2/users/{uid}/bookmarks", query=query, bundle=bundle)
        users_by_id = {
            str(u.get("id")): u
            for u in ((payload.get("includes") or {}).get("users") or [])
            if isinstance(u, dict) and u.get("id")
        }
        for post in payload.get("data") or []:
            if not isinstance(post, dict):
                continue
            pid = str(post.get("id") or "")
            if not pid or pid in seen_ids:
                continue
            if pid in stop_ids:
                stopped_at_since = True
                matched_since_id = pid
                break
            seen_ids.add(pid)
            bookmarks.append(_normalize_bookmark(post, users_by_id))
            if len(bookmarks) >= limit:
                break
        if stopped_at_since or len(bookmarks) >= limit:
            break
        next_tok = (payload.get("meta") or {}).get("next_token")
        if not next_tok or next_tok in seen_tokens:
            break
        seen_tokens.add(next_tok)
        pagination_token = next_tok

    return {
        "user_id": uid,
        "username": str(bundle.get("username") or ""),
        "count": len(bookmarks),
        "stopped_at_since_id": stopped_at_since,
        "matched_since_id": matched_since_id,
        "newest_id": bookmarks[0]["id"] if bookmarks else None,
        "bookmarks": bookmarks,
    }


def cmd_folders(token_path: pathlib.Path, max_pages: int) -> dict[str, Any]:
    max_pages = max(1, min(max_pages, 10))
    bundle = ensure_fresh_token(token_path, force_refresh=False)
    uid = bundle["user_id"]
    folders: list[dict[str, str]] = []
    seen_tokens: set[str] = set()
    pagination_token: str | None = None
    for _ in range(max_pages):
        query: dict[str, str] = {"max_results": "20"}
        if pagination_token:
            query["pagination_token"] = pagination_token
        payload, bundle = api_request(token_path, "GET", f"/2/users/{uid}/bookmarks/folders", query=query, bundle=bundle)
        for item in payload.get("data") or []:
            if isinstance(item, dict) and item.get("id"):
                folders.append({"id": str(item["id"]), "name": str(item.get("name") or "")})
        next_tok = (payload.get("meta") or {}).get("next_token")
        if not next_tok or next_tok in seen_tokens:
            break
        seen_tokens.add(next_tok)
        pagination_token = next_tok
    return {"user_id": uid, "count": len(folders), "folders": folders}


def cmd_folder_items(token_path: pathlib.Path, folder_id: str, max_pages: int) -> dict[str, Any]:
    if not ID_RE.match(folder_id):
        raise ValueError("invalid folder_id (must be 1-19 digits)")
    max_pages = max(1, min(max_pages, 10))
    bundle = ensure_fresh_token(token_path, force_refresh=False)
    uid = bundle["user_id"]
    tweet_ids: list[str] = []
    seen_tokens: set[str] = set()
    pagination_token: str | None = None
    for _ in range(max_pages):
        query: dict[str, str] = {"max_results": "20"}
        if pagination_token:
            query["pagination_token"] = pagination_token
        payload, bundle = api_request(
            token_path, "GET", f"/2/users/{uid}/bookmarks/folders/{folder_id}", query=query, bundle=bundle
        )
        for item in payload.get("data") or []:
            if isinstance(item, dict) and item.get("id"):
                tweet_ids.append(str(item["id"]))
        next_tok = (payload.get("meta") or {}).get("next_token")
        if not next_tok or next_tok in seen_tokens:
            break
        seen_tokens.add(next_tok)
        pagination_token = next_tok
    return {"folder_id": folder_id, "count": len(tweet_ids), "tweet_ids": tweet_ids}


def _require_folder_write(bundle: dict[str, Any]) -> None:
    if "bookmark.write" not in (bundle.get("scopes") or []):
        raise PermissionError("token is read-only (missing bookmark.write); re-run 'x-bookmarks.py auth --with-folders'")


def cmd_create_folder(token_path: pathlib.Path, name: str) -> dict[str, Any]:
    clean = name.strip()
    if not (1 <= len(clean) <= 25) or not clean.isprintable():
        raise ValueError("folder name must be 1-25 printable characters")
    bundle = ensure_fresh_token(token_path, force_refresh=False)
    _require_folder_write(bundle)
    payload, _ = api_request(
        token_path, "POST", f"/2/users/{bundle['user_id']}/bookmarks/folders", json_body={"name": clean}, bundle=bundle
    )
    return payload


def _tally_bulk_response(batch: list[str], resp: dict[str, Any]) -> tuple[list[str], list[dict[str, Any]]]:
    batch_set = set(batch)
    errors = resp.get("errors") or []
    failed_ids: set[str] = set()
    err_rows: list[dict[str, Any]] = []
    unattributed_error = False
    for err in errors:
        if not isinstance(err, dict):
            unattributed_error = True
            continue
        tid = str(err.get("tweet_id") or err.get("resource_id") or "")
        if tid:
            failed_ids.add(tid)
        else:
            unattributed_error = True
        err_rows.append(err)
    data = resp.get("data")
    succeeded: list[str] = []
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict) and item.get("bookmarked") is True:
                tid = str(item.get("tweet_id") or item.get("id") or "")
                if tid in batch_set and tid not in failed_ids:
                    succeeded.append(tid)
    elif isinstance(data, dict) and data.get("bookmarked") is True:
        if not err_rows:
            succeeded = list(batch)
        elif failed_ids and not unattributed_error:
            succeeded = [tid for tid in batch if tid not in failed_ids]
    return succeeded, err_rows


def cmd_tag_folder(token_path: pathlib.Path, folder_id: str, tweet_ids: list[str]) -> dict[str, Any]:
    if not ID_RE.match(folder_id):
        raise ValueError("invalid folder_id (must be 1-19 digits)")
    deduped: list[str] = []
    seen: set[str] = set()
    for tid in tweet_ids:
        if not ID_RE.match(tid):
            raise ValueError(f"invalid tweet_id: {tid!r}")
        if tid not in seen:
            seen.add(tid)
            deduped.append(tid)
    if not deduped:
        raise ValueError("at least one tweet_id is required")
    if len(deduped) > MAX_TAG_IDS_PER_CALL:
        raise ValueError(f"too many tweet_ids ({len(deduped)} > {MAX_TAG_IDS_PER_CALL} per invocation)")

    bundle = ensure_fresh_token(token_path, force_refresh=False)
    _require_folder_write(bundle)
    uid = bundle["user_id"]
    results: list[dict[str, Any]] = []
    all_succeeded: list[str] = []
    all_errors: list[dict[str, Any]] = []
    for i in range(0, len(deduped), BULK_CHUNK_SIZE):
        batch = deduped[i : i + BULK_CHUNK_SIZE]
        body: dict[str, Any] = {"folder_id": folder_id}
        if len(batch) == 1:
            body["tweet_id"] = batch[0]
        else:
            body["tweet_ids"] = batch
        idem_seed = f"tag-folder:{uid}:{folder_id}:{','.join(sorted(batch))}"
        idem_key = hashlib.sha256(idem_seed.encode("utf-8")).hexdigest()[:32]
        resp, bundle = api_request(
            token_path,
            "POST",
            f"/2/users/{uid}/bookmarks",
            json_body=body,
            extra_headers={"Idempotency-Key": idem_key},
            bundle=bundle,
        )
        ok_ids, errs = _tally_bulk_response(batch, resp)
        all_succeeded.extend(ok_ids)
        all_errors.extend(errs)
        results.append({"batch_size": len(batch), "tweet_ids": batch, "response": resp})
    failed_ids = [tid for tid in deduped if tid not in set(all_succeeded)]
    return {
        "folder_id": folder_id,
        "requested_count": len(deduped),
        "succeeded_count": len(all_succeeded),
        "failed_ids": failed_ids,
        "errors": all_errors,
        "batches": results,
    }


def run_self_test() -> int:
    """Offline loopback negative-control verification suite (zero live X API calls)."""
    global API_BASE, TOKEN_URL
    state: dict[str, Any] = {
        "access": "tok_init/+=&1",
        "refresh": "ref_init_1",
        "refreshes": 0,
        "force_401_count": 0,
        "redirect": False,
        "leak_500": False,
        "posts": [],
    }

    class Stub(http.server.BaseHTTPRequestHandler):
        def _json(self, code: int, data: dict[str, Any]) -> None:
            raw = json.dumps(data).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            p = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(p.query)
            if state["redirect"]:
                self.send_response(302)
                self.send_header("Location", "https://evil.example/leak")
                self.end_headers()
                return
            if state["force_401_count"] > 0:
                state["force_401_count"] -= 1
                self._json(401, {"title": "Unauthorized"})
                return
            if self.headers.get("Authorization") != f"Bearer {state['access']}":
                self._json(401, {"title": "Unauthorized"})
                return
            if state["leak_500"]:
                self._json(500, {"err": f"echo {state['access']}"})
                return
            if p.path == "/2/users/42/bookmarks":
                ptok = qs.get("pagination_token", [None])[0]
                if ptok is None:
                    self._json(
                        200,
                        {
                            "data": [{"id": "20", "text": "new", "author_id": "7", "article_title": {"title": "Note"}}],
                            "includes": {"users": [{"id": "7", "username": "dev", "name": "Dev"}]},
                            "meta": {"next_token": "p_empty"},
                        },
                    )
                elif ptok == "p_empty":
                    self._json(200, {"data": [], "meta": {"next_token": "p2"}})
                else:
                    self._json(
                        200,
                        {
                            "data": [{"id": "19", "text": "seen", "author_id": "7"}],
                            "includes": {"users": [{"id": "7", "username": "dev", "name": "Dev"}]},
                            "meta": {},
                        },
                    )
                return
            if p.path == "/2/users/42/bookmarks/folders":
                self._json(200, {"data": [{"id": "5", "name": "Ripe"}], "meta": {}})
                return
            self._json(404, {})

        def do_POST(self) -> None:  # noqa: N802
            p = urllib.parse.urlparse(self.path)
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode("utf-8")
            if p.path == "/2/oauth2/token":
                time.sleep(0.05)
                state["refreshes"] += 1
                state["access"] = f"tok_rot_{state['refreshes']}"
                state["refresh"] = f"ref_rot_{state['refreshes']}"
                self._json(
                    200,
                    {
                        "access_token": state["access"],
                        "refresh_token": state["refresh"],
                        "expires_in": 7200,
                        "scope": " ".join(SCOPES_FOLDERS),
                    },
                )
                return
            if self.headers.get("Authorization") != f"Bearer {state['access']}":
                self._json(401, {"title": "Unauthorized"})
                return
            body = json.loads(raw)
            state["posts"].append((p.path, self.headers.get("Idempotency-Key", ""), body))
            if "tweet_ids" in body:
                self._json(200, {"data": [{"tweet_id": t, "bookmarked": True} for t in body["tweet_ids"]]})
            else:
                self._json(200, {"data": {"bookmarked": True}})

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    orig_base, orig_tok = API_BASE, TOKEN_URL
    API_BASE = f"http://127.0.0.1:{srv.server_port}"
    TOKEN_URL = f"{API_BASE}/2/oauth2/token"

    try:
        with tempfile.TemporaryDirectory(prefix="xbm-selftest-") as td:
            root = pathlib.Path(td)
            # 1. Refuse token inside Git repository & symlink token/parent
            repo = root / "repo"
            (repo / ".git").mkdir(parents=True)
            try:
                _resolve_token_path(str(repo / "x-oauth-token.json"))
                raise AssertionError("failed to reject git repo token path")
            except ValueError:
                pass

            tok = root / "x-oauth-token.json"
            real = root / "real.json"
            real.write_text("{}", encoding="utf-8")
            tok.symlink_to(real)
            try:
                _resolve_token_path(str(tok))
                raise AssertionError("failed to reject symlink token path")
            except OSError:
                pass
            tok.unlink()

            # 2. Refuse over-privileged scopes & trailing-newline IDs
            try:
                validate_token_bundle(
                    {"client_id": "c", "user_id": "42", "access_token": "t", "scopes": ["tweet.write"]}
                )
                raise AssertionError("failed to reject tweet.write")
            except ValueError:
                pass
            assert ID_RE.match("123\n") is None

            # 3. PKCE S256 math
            ver, ch = _pkce_pair()
            assert 43 <= len(ver) <= 128
            assert ch == base64.urlsafe_b64encode(hashlib.sha256(ver.encode("ascii")).digest()).rstrip(b"=").decode("ascii")

            # 4. --no-auth blocks auth & --self-test; duplicate --token-file rejected; non-TTY auth rejected
            with contextlib.redirect_stderr(io.StringIO()):
                assert main(["--token-file", str(tok), "--no-auth", "auth"]) == 77
                assert main(["--token-file", str(tok), "--no-auth", "--self-test"]) == 77
                assert main(["--token-file", str(tok), "--token-file", str(root / "other.json"), "status"]) == 64
            saved_in = sys.stdin
            try:
                sys.stdin = io.StringIO("")
                with contextlib.redirect_stderr(io.StringIO()):
                    assert main(["--token-file", str(tok), "auth"]) == 77
            finally:
                sys.stdin = saved_in

            # 5. Pre-existing shared parent dir permissions are NOT mutated
            shared_dir = root / "shared"
            shared_dir.mkdir(mode=0o755)
            os.chmod(str(shared_dir), 0o755)
            _ensure_parent_dir(shared_dir)
            assert stat.S_IMODE(shared_dir.stat().st_mode) == 0o755

            # 6. Concurrent 401 refresh double-check under flock + repeatable --since-id across empty page
            tok.write_text(
                json.dumps(
                    {
                        "client_id": "cid",
                        "user_id": "42",
                        "username": "dev",
                        "access_token": state["access"],
                        "refresh_token": state["refresh"],
                        "scopes": list(SCOPES_FOLDERS),
                        "expires_at": int(time.time()) + 3600,
                    }
                ),
                encoding="utf-8",
            )
            tok.chmod(0o600)
            state["force_401_count"] = 2
            errs: list[Exception] = []

            def w() -> None:
                try:
                    cmd_folders(tok, 1)
                except Exception as exc:  # noqa: BLE001
                    errs.append(exc)

            t1, t2 = threading.Thread(target=w), threading.Thread(target=w)
            t1.start()
            t2.start()
            t1.join(timeout=5)
            t2.join(timeout=5)
            assert not errs and state["refreshes"] == 1
            assert stat.S_IMODE(tok.stat().st_mode) == 0o600

            res = cmd_list(tok, limit=20, since_ids=["9999", "19"], max_pages=5)
            assert res["stopped_at_since_id"] and res["matched_since_id"] == "19"
            assert res["count"] == 1 and res["bookmarks"][0]["article_title"] == "Note"

            # 7. Bulk >25 chunking asserts tweet_ids vs singular tweet_id & fail-closed _tally_bulk_response
            tag_res = cmd_tag_folder(tok, "5", [str(100 + i) for i in range(26)])
            assert [b["batch_size"] for b in tag_res["batches"]] == [25, 1]
            assert tag_res["succeeded_count"] == 26 and tag_res["failed_ids"] == []
            assert "tweet_ids" in state["posts"][0][2] and "tweet_id" in state["posts"][1][2]
            assert all(len(p[1]) == 32 for p in state["posts"])
            for bad_resp in (
                {"data": {"bookmarked": False}},
                {"errors": [{"title": "Forbidden", "detail": "Folder not found"}]},
                {},
                {"data": {"bookmarked": True}, "errors": [{"title": "Unattributed"}]},
            ):
                assert _tally_bulk_response(["1001", "1002"], bad_resp)[0] == []

            # 8. Redirect blocked + error redaction + read-only folder write rejected
            state["redirect"] = True
            try:
                cmd_folders(tok, 1)
                raise AssertionError("failed to block redirect")
            except RuntimeError as exc:
                assert "redirect blocked" in str(exc)
            state["redirect"] = False

            state["leak_500"] = True
            try:
                cmd_folders(tok, 1)
                raise AssertionError("expected 500 error")
            except RuntimeError as exc:
                assert state["access"] not in str(exc) and REDACT_MARKER in str(exc)
            state["leak_500"] = False

            ro = json.loads(tok.read_text(encoding="utf-8"))
            ro["scopes"] = list(SCOPES_READONLY)
            tok.write_text(json.dumps(ro), encoding="utf-8")
            try:
                cmd_create_folder(tok, "Ripe")
                raise AssertionError("read-only token allowed create-folder")
            except PermissionError:
                pass
    finally:
        API_BASE, TOKEN_URL = orig_base, orig_tok
        srv.shutdown()
        srv.server_close()
        th.join(timeout=3)

    print("x-bookmarks self-test: ok (10 security & contract controls)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="x-bookmarks.py", description="Least-privilege X Bookmarks CLI (OAuth 2.0 PKCE)")
    ap.add_argument(
        "--token-file",
        action=_SingleUseOption,
        default=DEFAULT_TOKEN_PATH,
        help="Token JSON path (outside Git; single-use flag; default ~/.config/hype-or-ripe/x-oauth-token.json)",
    )
    ap.add_argument("--no-auth", action="store_true", help="Disable auth and --self-test (for hardened broker wrappers)")
    ap.add_argument("--self-test", action="store_true", help="Run offline loopback security & contract self-test suite")
    sub = ap.add_subparsers(dest="cmd")

    sub.add_parser("status", help="Show non-secret configuration and token expiry status")

    p_auth = sub.add_parser("auth", help="Run interactive human-Terminal OAuth 2.0 PKCE login")
    p_auth.add_argument("--with-folders", action="store_true", help="Include bookmark.write for append-only folder filing")
    p_auth.add_argument("--port", type=int, default=8765, help="Loopback callback port (1024..65535)")
    p_auth.add_argument("--headless", action="store_true", help="Print auth URL and paste full callback URL via hidden prompt")

    p_list = sub.add_parser("list", help="List recent bookmarks (stops at any --since-id watermark)")
    p_list.add_argument("--limit", type=int, default=20)
    p_list.add_argument("--since-id", action="append", default=[], help="Repeatable or comma-separated stop IDs")
    p_list.add_argument("--max-pages", type=int, default=3)

    p_folders = sub.add_parser("folders", help="List Bookmark folders")
    p_folders.add_argument("--max-pages", type=int, default=5)

    p_fi = sub.add_parser("folder-items", help="List Post IDs inside a Bookmark folder")
    p_fi.add_argument("folder_id")
    p_fi.add_argument("--max-pages", type=int, default=5)

    p_cf = sub.add_parser("create-folder", help="Create a Bookmark folder (1-25 chars; requires bookmark.write)")
    p_cf.add_argument("name")

    p_tf = sub.add_parser("tag-folder", help="Bulk-assign Post IDs into a Bookmark folder (append-only, max 100)")
    p_tf.add_argument("folder_id")
    p_tf.add_argument("tweet_ids", nargs="+")
    return ap


def main(argv: list[str] | None = None) -> int:
    os.umask(0o077)
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) and exc.code == 0 else 64

    if args.no_auth and args.self_test:
        print("x-bookmarks: '--self-test' disabled by --no-auth broker policy", file=sys.stderr)
        return 77
    if args.self_test:
        return run_self_test()
    if not args.cmd:
        parser.print_help(sys.stderr)
        return 64
    if args.cmd == "auth" and args.no_auth:
        print("x-bookmarks: 'auth' disabled by --no-auth broker policy", file=sys.stderr)
        return 77

    try:
        token_path = _resolve_token_path(args.token_file)
        if args.cmd == "status":
            out = cmd_status(token_path)
        elif args.cmd == "auth":
            out = cmd_auth(token_path, args.with_folders, args.port, args.headless)
        elif args.cmd == "list":
            out = cmd_list(token_path, args.limit, args.since_id, args.max_pages)
        elif args.cmd == "folders":
            out = cmd_folders(token_path, args.max_pages)
        elif args.cmd == "folder-items":
            out = cmd_folder_items(token_path, args.folder_id, args.max_pages)
        elif args.cmd == "create-folder":
            out = cmd_create_folder(token_path, args.name)
        elif args.cmd == "tag-folder":
            out = cmd_tag_folder(token_path, args.folder_id, args.tweet_ids)
        else:
            print(f"x-bookmarks: unsupported command {args.cmd!r}", file=sys.stderr)
            return 64
    except json.JSONDecodeError as exc:
        bundle = None
        try:
            bundle = load_token_bundle(_resolve_token_path(args.token_file))
        except Exception:  # noqa: BLE001
            pass
        print(f"x-bookmarks: invalid JSON: {redact_secrets(str(exc), _token_secrets(bundle))}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"x-bookmarks: {exc}", file=sys.stderr)
        return 64
    except PermissionError as exc:
        print(f"x-bookmarks: {exc}", file=sys.stderr)
        return 77
    except FileNotFoundError as exc:
        print(f"x-bookmarks: {exc}", file=sys.stderr)
        return 78
    except Exception as exc:  # noqa: BLE001
        bundle = None
        try:
            bundle = load_token_bundle(_resolve_token_path(args.token_file))
        except Exception:  # noqa: BLE001
            pass
        print(f"x-bookmarks: {redact_secrets(str(exc), _token_secrets(bundle))}", file=sys.stderr)
        return 1

    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

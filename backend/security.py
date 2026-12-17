"""Server-side client credential registry, device authorization, and short-lived WS tickets."""

from collections import OrderedDict
from dataclasses import dataclass
import json
import re
import secrets
import threading
import time
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple
from urllib.parse import urlparse

from api.adapters import (
    CLIENT_TYPE_DEFAULT_SCOPES,
    ClientIdentity,
    DESKTOP_SCOPES,
    ESP32_S3_SCOPES,
    LEGACY_API_SCOPES,
)


_DEVICE_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")


def normalize_origin(origin: Optional[str]) -> Optional[str]:
    """Normalize an HTTP/HTTPS Origin header to 'scheme://netloc' or return None if invalid."""
    if not origin or not isinstance(origin, str):
        return None
    raw = origin.strip()
    if not raw or raw.lower() == "null" or raw == "*":
        return None
    if any(ch.isspace() for ch in raw):
        return None
    try:
        parsed = urlparse(raw)
    except Exception:
        return None
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        return None
    if not parsed.netloc or parsed.username or parsed.password:
        return None
    if parsed.path not in ("", "/") or parsed.params or parsed.query or parsed.fragment:
        return None
    return f"{scheme}://{parsed.netloc.lower()}"


def extract_origin_from_referer(referer: Optional[str]) -> Optional[str]:
    """Extract normalized 'scheme://netloc' origin from a Referer URL header."""
    if not referer or not isinstance(referer, str):
        return None
    try:
        parsed = urlparse(referer.strip())
    except Exception:
        return None
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https") or not parsed.netloc:
        return None
    return f"{scheme}://{parsed.netloc.lower()}"


def build_allowed_origin_set(
    allowed_origins: Sequence[str],
    port: Optional[int] = None,
    tls_enabled: bool = False,
) -> FrozenSet[str]:
    """Build normalized allowed origin set, never enabling wildcard '*'."""
    normalized = []
    for item in allowed_origins or ():
        norm = normalize_origin(item)
        if norm is not None:
            normalized.append(norm)
    if not normalized:
        defaults = [
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:8000",
            "http://127.0.0.1:8000",
        ]
        if port and port not in (3000, 5173, 8000):
            defaults.extend([f"http://127.0.0.1:{port}", f"http://localhost:{port}"])
        normalized.extend(defaults)
    if tls_enabled:
        effective_port = port or 8000
        for scheme_host in (f"https://127.0.0.1:{effective_port}", f"https://localhost:{effective_port}"):
            if scheme_host not in normalized:
                normalized.append(scheme_host)
    return frozenset(normalized)


def is_allowed_origin(origin: Optional[str], allowed_set: FrozenSet[str]) -> bool:
    """Return True if origin normalizes cleanly to an entry in allowed_set."""
    norm = normalize_origin(origin)
    return norm is not None and norm in allowed_set

WEB_DEFAULT_SCOPES: FrozenSet[str] = DESKTOP_SCOPES
EXTENDED_TYPE_SCOPES: Dict[str, FrozenSet[str]] = {
    **CLIENT_TYPE_DEFAULT_SCOPES,
    "web": WEB_DEFAULT_SCOPES,
    "device": ESP32_S3_SCOPES,
}


def validate_device_id_format(device_id: Optional[str]) -> bool:
    """Return True if device_id matches the safe identifier pattern."""
    if not isinstance(device_id, str):
        return False
    return bool(_DEVICE_ID_RE.match(device_id.strip()))


def parse_client_keys_source(raw_keys: Any) -> List[Tuple[str, ClientIdentity]]:
    """Parse server-side client credential registry without logging secret values."""
    if raw_keys is None:
        return []
    if isinstance(raw_keys, str):
        stripped = raw_keys.strip()
        if not stripped:
            return []
        try:
            raw_keys = json.loads(stripped)
        except Exception as exc:
            raise ValueError("Invalid ARIS_CLIENT_KEYS JSON configuration.") from exc

    entries: List[Tuple[str, ClientIdentity]] = []
    if isinstance(raw_keys, dict):
        for k, meta in raw_keys.items():
            if not isinstance(meta, dict):
                raise ValueError("Each ARIS_CLIENT_KEYS entry must be a JSON object.")
            if "api_key" in meta:
                secret_val = str(meta["api_key"] or "").strip()
                client_id = str(meta.get("client_id") or k).strip()
            else:
                secret_val = str(k or "").strip()
                client_id = str(meta.get("client_id") or "").strip()
            client_type = str(meta.get("client_type") or "api_client").strip()
            if not secret_val or not client_id:
                raise ValueError("Client credential entry requires non-empty key and client_id.")
            if client_id == "legacy":
                raise ValueError("client_id 'legacy' is reserved and cannot be used for API credentials.")
            if client_type not in EXTENDED_TYPE_SCOPES and "scopes" not in meta:
                raise ValueError(f"Unknown client_type '{client_type}' without explicit scopes.")
            raw_scopes = meta.get("scopes")
            scopes = (
                frozenset(str(s).strip() for s in raw_scopes if str(s).strip())
                if raw_scopes is not None
                else EXTENDED_TYPE_SCOPES[client_type]
            )
            entries.append(
                (secret_val, ClientIdentity(client_id=client_id, client_type=client_type, scopes=scopes))
            )
        return entries

    raise ValueError("ARIS_CLIENT_KEYS must be a JSON object mapping.")


def parse_device_keys_source(raw_keys: Any) -> List[Tuple[str, ClientIdentity]]:
    """Parse ARIS_DEVICE_KEYS JSON supporting {device_id: token} or {token: {client_id, ...}}."""
    if raw_keys is None:
        return []
    if isinstance(raw_keys, str):
        stripped = raw_keys.strip()
        if not stripped:
            return []
        try:
            raw_keys = json.loads(stripped)
        except Exception as exc:
            raise ValueError("Invalid ARIS_DEVICE_KEYS JSON configuration.") from exc

    if not isinstance(raw_keys, dict):
        raise ValueError("ARIS_DEVICE_KEYS must be a JSON object mapping.")

    entries: List[Tuple[str, ClientIdentity]] = []
    for k, val in raw_keys.items():
        if isinstance(val, str):
            device_id = str(k or "").strip()
            token = val.strip()
            if not validate_device_id_format(device_id) or not token or device_id == "legacy":
                raise ValueError("ARIS_DEVICE_KEYS string mapping requires valid non-legacy device_id and non-empty token.")
            entries.append(
                (
                    token,
                    ClientIdentity(
                        client_id=device_id,
                        client_type="esp32_s3",
                        scopes=ESP32_S3_SCOPES,
                    ),
                )
            )
        elif isinstance(val, dict):
            if "device_token" in val or "api_key" in val:
                token = str(val.get("device_token") or val.get("api_key") or "").strip()
                device_id = str(val.get("device_id") or val.get("client_id") or k).strip()
            else:
                token = str(k or "").strip()
                device_id = str(val.get("device_id") or val.get("client_id") or "").strip()
            if not validate_device_id_format(device_id) or not token:
                raise ValueError("ARIS_DEVICE_KEYS object mapping requires valid device_id and non-empty token.")
            raw_scopes = val.get("scopes")
            scopes = (
                frozenset(str(s).strip() for s in raw_scopes if str(s).strip())
                if raw_scopes is not None
                else ESP32_S3_SCOPES
            )
            entries.append(
                (
                    token,
                    ClientIdentity(
                        client_id=device_id,
                        client_type="esp32_s3",
                        scopes=scopes,
                    ),
                )
            )
        else:
            raise ValueError("Each ARIS_DEVICE_KEYS entry must be a token string or config object.")
    return entries


def build_auth_registries(
    api_key: Optional[str] = None,
    client_keys: Optional[Any] = None,
    device_keys: Optional[Any] = None,
) -> Tuple[List[Tuple[str, ClientIdentity]], List[Tuple[str, ClientIdentity]]]:
    """Return (client_registry, device_registry) without mutating or exposing secrets."""
    clients = parse_client_keys_source(client_keys)
    devices = parse_device_keys_source(device_keys)

    # Also register any esp32_s3 / device entries declared inside ARIS_CLIENT_KEYS as valid devices
    existing_dev_pairs = {(sec, ident.client_id) for sec, ident in devices}
    for sec, ident in clients:
        if ident.client_type in ("esp32_s3", "device") and (sec, ident.client_id) not in existing_dev_pairs:
            devices.append((sec, ident))

    if api_key and api_key.strip():
        clients.append(
            (
                api_key.strip(),
                ClientIdentity(
                    client_id="api_default",
                    client_type="api_client",
                    scopes=LEGACY_API_SCOPES,
                ),
            )
        )

    return clients, devices


def match_secret(provided: Optional[str], registry: List[Tuple[str, ClientIdentity]]) -> Optional[ClientIdentity]:
    """Constant-time credential lookup returning server-side ClientIdentity or None."""
    if not provided or not isinstance(provided, str):
        return None
    matched: Optional[ClientIdentity] = None
    for secret_val, identity in registry:
        if secrets.compare_digest(provided, secret_val):
            matched = identity
    return matched


@dataclass(frozen=True)
class TicketRecord:
    """Short-lived single-use WebSocket ticket bound to a verified ClientIdentity."""

    ticket: str
    identity: ClientIdentity
    expires_at: float


class WebSocketTicketStore:
    """Stores single-use WebSocket tickets and server-issued loopback browser tokens."""

    def __init__(
        self,
        ticket_ttl_seconds: float = 60.0,
        max_tickets: int = 512,
        max_principals: int = 1024,
    ) -> None:
        self._ticket_ttl = max(5.0, float(ticket_ttl_seconds))
        self._max_tickets = max_tickets
        self._max_principals = max_principals
        self._lock = threading.Lock()
        self._tickets: "OrderedDict[str, TicketRecord]" = OrderedDict()
        self._browser_tokens: "OrderedDict[str, Tuple[ClientIdentity, float]]" = OrderedDict()
        self._csrf_tokens: "OrderedDict[str, float]" = OrderedDict()

    def issue_csrf_token(self, ttl_seconds: float = 86400.0) -> str:
        """Mint and track a cryptographically random CSRF double-submit token."""
        now = time.time()
        token = secrets.token_urlsafe(32)
        with self._lock:
            stale = [k for k, exp in self._csrf_tokens.items() if exp <= now]
            for k in stale:
                self._csrf_tokens.pop(k, None)
            while len(self._csrf_tokens) >= self._max_principals:
                self._csrf_tokens.popitem(last=False)
            self._csrf_tokens[token] = now + max(60.0, float(ttl_seconds))
        return token

    def verify_csrf_token(self, cookie_token: Optional[str], header_token: Optional[str]) -> bool:
        """Verify CSRF double-submit header matches cookie and was server-issued."""
        if not cookie_token or not header_token:
            return False
        if not isinstance(cookie_token, str) or not isinstance(header_token, str):
            return False
        c_val = cookie_token.strip()
        h_val = header_token.strip()
        if not c_val or not h_val or not secrets.compare_digest(c_val, h_val):
            return False
        now = time.time()
        with self._lock:
            exp = self._csrf_tokens.get(c_val)
            if exp is None or exp <= now:
                self._csrf_tokens.pop(c_val, None)
                return False
            self._csrf_tokens.move_to_end(c_val)
            return True

    def _prune_tickets_locked(self, now: float) -> None:
        expired = [k for k, rec in self._tickets.items() if rec.expires_at <= now]
        for k in expired:
            self._tickets.pop(k, None)
        while len(self._tickets) > self._max_tickets:
            self._tickets.popitem(last=False)

    def issue_ws_ticket(self, identity: ClientIdentity) -> Tuple[str, int]:
        """Mint a single-use cryptographically random WS ticket for a verified identity."""
        now = time.time()
        ticket = secrets.token_urlsafe(32)
        expires_at = now + self._ticket_ttl
        rec = TicketRecord(ticket=ticket, identity=identity, expires_at=expires_at)
        with self._lock:
            self._prune_tickets_locked(now)
            self._tickets[ticket] = rec
        return ticket, int(self._ticket_ttl)

    def consume_ws_ticket(self, ticket: Optional[str]) -> Optional[ClientIdentity]:
        """Atomically validate and consume a single-use WS ticket."""
        if not ticket or not isinstance(ticket, str):
            return None
        clean = ticket.strip()
        if not clean:
            return None
        now = time.time()
        with self._lock:
            self._prune_tickets_locked(now)
            rec = self._tickets.pop(clean, None)
            if rec is None or rec.expires_at <= now:
                return None
            return rec.identity

    def get_or_issue_loopback_principal(
        self,
        existing_token: Optional[str] = None,
        ttl_seconds: float = 86400.0,
    ) -> Tuple[str, ClientIdentity]:
        """Resolve an existing server-minted loopback browser token or mint a distinct new one."""
        now = time.time()
        with self._lock:
            # Prune stale principals
            stale = [tok for tok, (_id, exp) in self._browser_tokens.items() if exp <= now]
            for tok in stale:
                self._browser_tokens.pop(tok, None)

            if existing_token and isinstance(existing_token, str):
                clean_tok = existing_token.strip()
                existing = self._browser_tokens.get(clean_tok)
                if existing is not None and existing[1] > now:
                    self._browser_tokens.move_to_end(clean_tok)
                    return clean_tok, existing[0]

            while len(self._browser_tokens) >= self._max_principals:
                self._browser_tokens.popitem(last=False)

            new_token = secrets.token_urlsafe(32)
            assigned_id = f"web-{secrets.token_hex(8)}"
            identity = ClientIdentity(
                client_id=assigned_id,
                client_type="web",
                scopes=WEB_DEFAULT_SCOPES,
            )
            self._browser_tokens[new_token] = (identity, now + ttl_seconds)
            return new_token, identity

    def resolve_loopback_principal(self, token: Optional[str]) -> Optional[ClientIdentity]:
        """Look up an active server-minted loopback token without issuing a new one."""
        if not token or not isinstance(token, str):
            return None
        clean_tok = token.strip()
        if not clean_tok:
            return None
        now = time.time()
        with self._lock:
            entry = self._browser_tokens.get(clean_tok)
            if entry is None:
                return None
            if entry[1] <= now:
                self._browser_tokens.pop(clean_tok, None)
                return None
            self._browser_tokens.move_to_end(clean_tok)
            return entry[0]


def authorize_device_connection(
    *,
    requested_device_id: Optional[str],
    header_device_token: Optional[str],
    header_api_key: Optional[str],
    auth_enabled: bool,
    client_registry: List[Tuple[str, ClientIdentity]],
    device_registry: List[Tuple[str, ClientIdentity]],
    allowed_device_ids: Tuple[str, ...],
) -> Tuple[Optional[ClientIdentity], Optional[str]]:
    """Authenticate an ESP32-S3 device connection without relying on client-supplied device_id alone.

    Returns (ClientIdentity, None) on success, or (None, rejection_reason) on failure.
    """
    clean_requested = (requested_device_id or "").strip() or None
    if clean_requested is not None and not validate_device_id_format(clean_requested):
        return None, "Invalid device_id format."

    allowset = frozenset(d for d in allowed_device_ids if validate_device_id_format(d))

    # Strict device registry mode (per-device credentials configured)
    if device_registry:
        dev_identity = match_secret(header_device_token, device_registry) or match_secret(
            header_api_key, device_registry
        )
        if dev_identity is None:
            return None, "Missing or invalid per-device authentication credentials."
        if clean_requested is not None and clean_requested != dev_identity.client_id:
            return None, "Requested device_id does not match authenticated device credential."
        if allowset and dev_identity.client_id not in allowset:
            return None, "Authenticated device_id is not in ARIS_ALLOWED_DEVICE_IDS allowlist."
        return dev_identity, None

    # Allowlist or global auth mode without per-device keys
    if auth_enabled or allowset:
        if not allowset:
            return None, "No device credentials or ARIS_ALLOWED_DEVICE_IDS configured for authenticated server."
        if auth_enabled:
            # Verify shared/legacy API key header or registered client credential
            matched = match_secret(header_api_key, client_registry) or match_secret(
                header_device_token, client_registry
            )
            if matched is None:
                return None, "Missing or invalid device/API authentication key."
            if matched.client_type == "web":
                return None, "Web client credentials cannot authenticate as hardware devices."
        target_id = clean_requested or (next(iter(allowset)) if len(allowset) == 1 else None)
        if not target_id or target_id not in allowset:
            return None, "Unauthorized or unregistered device_id."
        return (
            ClientIdentity(
                client_id=target_id,
                client_type="esp32_s3",
                scopes=ESP32_S3_SCOPES,
            ),
            None,
        )

    # Loopback development mode (127.0.0.1, no auth / no device registry / no allowlist)
    dev_id = clean_requested or "esp32-s3-1"
    return (
        ClientIdentity(
            client_id=dev_id,
            client_type="esp32_s3",
            scopes=ESP32_S3_SCOPES,
        ),
        None,
    )

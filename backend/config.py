
"""Configuration and structured logging setup for the ARIS Phase 1 backend."""

from dataclasses import dataclass, field
import logging
import os
from pathlib import Path
from typing import List, Optional, Tuple


REPO_ROOT = Path(__file__).resolve().parent.parent
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


def _parse_bool(raw: Optional[str], default: bool = False) -> bool:
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def validate_network_binding(
    host: str,
    allow_lan: bool,
    api_key: Optional[str],
    client_keys: Optional[str] = None,
    device_keys: Optional[str] = None,
) -> None:
    """Validate bind address and require explicit opt-in plus credentials for LAN access."""
    clean_host = (host or "").strip()
    is_loopback = clean_host in LOOPBACK_HOSTS
    if not is_loopback and not allow_lan:
        raise ValueError(
            f"Binding to non-loopback address '{clean_host}' requires explicit operator opt-in via ARIS_ALLOW_LAN=true or '--lan'."
        )
    has_creds = bool(
        (api_key and api_key.strip())
        or (client_keys and str(client_keys).strip())
        or (device_keys and str(device_keys).strip())
    )
    if (not is_loopback or allow_lan) and not has_creds:
        raise ValueError(
            "LAN access or non-loopback binding requires ARIS_API_KEY, ARIS_CLIENT_KEYS, or ARIS_DEVICE_KEYS. Refusing to start insecure backend server."
        )


def _resolve_optional_path(raw: Optional[str]) -> Optional[Path]:
    if raw is None or not raw.strip():
        return None
    cand = Path(raw.strip())
    if not cand.is_absolute():
        cand = (REPO_ROOT / cand).resolve()
    return cand


def validate_tls_config(
    *,
    host: str,
    allow_lan: bool,
    tls_enabled: bool = False,
    ssl_certfile: Optional[Path] = None,
    ssl_keyfile: Optional[Path] = None,
    ssl_ca_certs: Optional[Path] = None,
    behind_tls_proxy: bool = False,
    require_tls_on_lan: bool = False,
) -> bool:
    """Validate TLS certificate/key paths and optional strict LAN TLS enforcement.

    Returns True when native Uvicorn TLS termination is active, False otherwise.
    """
    has_cert = ssl_certfile is not None
    has_key = ssl_keyfile is not None
    if has_cert != has_key:
        raise ValueError("Both ARIS_SSL_CERTFILE and ARIS_SSL_KEYFILE must be configured together.")

    if tls_enabled and not (has_cert and has_key):
        raise ValueError("ARIS_TLS_ENABLED=true requires both ARIS_SSL_CERTFILE and ARIS_SSL_KEYFILE.")

    for label, path_obj in (
        ("ARIS_SSL_CERTFILE", ssl_certfile),
        ("ARIS_SSL_KEYFILE", ssl_keyfile),
        ("ARIS_SSL_CA_CERTS", ssl_ca_certs),
    ):
        if path_obj is not None:
            if not path_obj.is_file():
                raise ValueError(f"Configured {label} file does not exist.")
            if path_obj.stat().st_size == 0:
                raise ValueError(f"Configured {label} file is empty.")

    native_tls_active = bool(has_cert and has_key)
    clean_host = (host or "").strip()
    is_loopback = clean_host in LOOPBACK_HOSTS
    if require_tls_on_lan and (allow_lan or not is_loopback) and not (native_tls_active or behind_tls_proxy):
        raise ValueError(
            "ARIS_REQUIRE_TLS_ON_LAN=true forbids cleartext LAN exposure. "
            "Configure ARIS_SSL_CERTFILE + ARIS_SSL_KEYFILE (HTTPS/WSS) or ARIS_BEHIND_TLS_PROXY=true."
        )
    return native_tls_active


def _load_dotenv_if_present(env_path: Optional[Path] = None) -> None:
    """Load key=value pairs from .env without overriding existing environment variables."""
    target = env_path or (REPO_ROOT / ".env")
    if not target.is_file():
        return
    try:
        for raw_line in target.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
    except Exception:
        # Never crash startup or leak file contents on malformed .env
        pass


def _parse_origins(raw: str) -> List[str]:
    if not raw or not raw.strip():
        return [
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:8000",
            "http://127.0.0.1:8000",
        ]
    return [item.strip() for item in raw.split(",") if item.strip()]


def _parse_csv(raw: Optional[str]) -> Tuple[str, ...]:
    if not raw or not raw.strip():
        return ()
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def _parse_float(raw: Optional[str], default: float, min_val: float = 0.1) -> float:
    if raw is None or not raw.strip():
        return default
    try:
        val = float(raw.strip())
        return val if val >= min_val else default
    except ValueError:
        return default


def _parse_int(raw: Optional[str], default: int, min_val: int = 1, max_val: int = 65535) -> int:
    if raw is None or not raw.strip():
        return default
    try:
        val = int(raw.strip())
        return val if min_val <= val <= max_val else default
    except ValueError:
        return default


@dataclass(frozen=True)
class BackendConfig:
    """Environment-driven settings for the ARIS Phase 1 backend."""

    host: str = "127.0.0.1"
    port: int = 8000
    allow_lan: bool = False
    allowed_origins: List[str] = field(default_factory=list)
    aris_config_path: Path = REPO_ROOT / "config.json"
    request_timeout_seconds: float = 60.0
    ws_send_timeout_seconds: float = 5.0
    device_heartbeat_timeout_seconds: float = 45.0
    ws_ticket_ttl_seconds: float = 60.0
    log_level: str = "INFO"
    api_key: Optional[str] = field(default=None, repr=False)
    client_keys: Optional[str] = field(default=None, repr=False)
    device_keys: Optional[str] = field(default=None, repr=False)
    allowed_device_ids: Tuple[str, ...] = ()
    http_rate_limit_requests: int = 120
    http_rate_limit_window_seconds: float = 60.0
    auth_rate_limit_attempts: int = 20
    auth_rate_limit_window_seconds: float = 60.0
    ws_rate_limit_messages: int = 60
    ws_rate_limit_window_seconds: float = 10.0
    max_json_body_bytes: int = 65536
    max_ws_message_bytes: int = 16384
    tls_enabled: bool = False
    ssl_certfile: Optional[Path] = None
    ssl_keyfile: Optional[Path] = None
    ssl_ca_certs: Optional[Path] = None
    behind_tls_proxy: bool = False
    require_tls_on_lan: bool = False

    @classmethod
    def from_env(cls, env_file: Optional[Path] = None) -> "BackendConfig":
        """Build BackendConfig from environment variables (and optional .env file)."""
        _load_dotenv_if_present(env_file)

        host = os.environ.get("ARIS_BACKEND_HOST", "127.0.0.1").strip() or "127.0.0.1"
        port = _parse_int(os.environ.get("ARIS_BACKEND_PORT"), default=8000)
        allow_lan = _parse_bool(os.environ.get("ARIS_ALLOW_LAN"), default=False)
        allowed_origins = _parse_origins(os.environ.get("ARIS_ALLOWED_ORIGINS", ""))

        raw_cfg_path = os.environ.get("ARIS_CONFIG_PATH", "").strip()
        if raw_cfg_path:
            cfg_path = Path(raw_cfg_path)
            if not cfg_path.is_absolute():
                cfg_path = (REPO_ROOT / cfg_path).resolve()
        else:
            cfg_path = REPO_ROOT / "config.json"

        request_timeout = _parse_float(os.environ.get("ARIS_REQUEST_TIMEOUT"), default=60.0, min_val=1.0)
        ws_timeout = _parse_float(os.environ.get("ARIS_WS_SEND_TIMEOUT"), default=5.0, min_val=0.5)
        hb_timeout = _parse_float(
            os.environ.get("ARIS_DEVICE_HEARTBEAT_TIMEOUT"), default=45.0, min_val=5.0
        )
        ws_ticket_ttl = _parse_float(
            os.environ.get("ARIS_WS_TICKET_TTL"), default=60.0, min_val=5.0
        )
        log_level = (os.environ.get("ARIS_LOG_LEVEL", "INFO").strip() or "INFO").upper()

        raw_key = os.environ.get("ARIS_API_KEY", "").strip()
        api_key = raw_key if raw_key else None
        raw_client_keys = os.environ.get("ARIS_CLIENT_KEYS", "").strip()
        client_keys = raw_client_keys if raw_client_keys else None
        raw_device_keys = os.environ.get("ARIS_DEVICE_KEYS", "").strip()
        device_keys = raw_device_keys if raw_device_keys else None
        allowed_device_ids = _parse_csv(os.environ.get("ARIS_ALLOWED_DEVICE_IDS"))

        http_rl_reqs = _parse_int(os.environ.get("ARIS_HTTP_RATE_LIMIT_REQUESTS"), default=120, min_val=1, max_val=100000)
        http_rl_win = _parse_float(os.environ.get("ARIS_HTTP_RATE_LIMIT_WINDOW"), default=60.0, min_val=0.5)
        auth_rl_attempts = _parse_int(os.environ.get("ARIS_AUTH_RATE_LIMIT_ATTEMPTS"), default=20, min_val=1, max_val=10000)
        auth_rl_win = _parse_float(os.environ.get("ARIS_AUTH_RATE_LIMIT_WINDOW"), default=60.0, min_val=0.5)
        ws_rl_msgs = _parse_int(os.environ.get("ARIS_WS_RATE_LIMIT_MESSAGES"), default=60, min_val=1, max_val=100000)
        ws_rl_win = _parse_float(os.environ.get("ARIS_WS_RATE_LIMIT_WINDOW"), default=10.0, min_val=0.5)
        max_json_bytes = _parse_int(
            os.environ.get("ARIS_MAX_JSON_BODY_BYTES"),
            default=65536,
            min_val=256,
            max_val=1048576,
        )
        max_ws_bytes = _parse_int(
            os.environ.get("ARIS_MAX_WS_MESSAGE_BYTES"),
            default=16384,
            min_val=256,
            max_val=1048576,
        )
        ssl_certfile = _resolve_optional_path(os.environ.get("ARIS_SSL_CERTFILE"))
        ssl_keyfile = _resolve_optional_path(os.environ.get("ARIS_SSL_KEYFILE"))
        ssl_ca_certs = _resolve_optional_path(os.environ.get("ARIS_SSL_CA_CERTS"))
        tls_env_raw = os.environ.get("ARIS_TLS_ENABLED")
        tls_enabled = _parse_bool(
            tls_env_raw,
            default=bool(ssl_certfile is not None and ssl_keyfile is not None),
        )
        behind_tls_proxy = _parse_bool(os.environ.get("ARIS_BEHIND_TLS_PROXY"), default=False)
        require_tls_on_lan = _parse_bool(os.environ.get("ARIS_REQUIRE_TLS_ON_LAN"), default=False)

        return cls(
            host=host,
            port=port,
            allow_lan=allow_lan,
            allowed_origins=allowed_origins,
            aris_config_path=cfg_path,
            request_timeout_seconds=request_timeout,
            ws_send_timeout_seconds=ws_timeout,
            device_heartbeat_timeout_seconds=hb_timeout,
            ws_ticket_ttl_seconds=ws_ticket_ttl,
            log_level=log_level,
            api_key=api_key,
            client_keys=client_keys,
            device_keys=device_keys,
            allowed_device_ids=allowed_device_ids,
            http_rate_limit_requests=http_rl_reqs,
            http_rate_limit_window_seconds=http_rl_win,
            auth_rate_limit_attempts=auth_rl_attempts,
            auth_rate_limit_window_seconds=auth_rl_win,
            ws_rate_limit_messages=ws_rl_msgs,
            ws_rate_limit_window_seconds=ws_rl_win,
            max_json_body_bytes=max_json_bytes,
            max_ws_message_bytes=max_ws_bytes,
            tls_enabled=tls_enabled,
            ssl_certfile=ssl_certfile,
            ssl_keyfile=ssl_keyfile,
            ssl_ca_certs=ssl_ca_certs,
            behind_tls_proxy=behind_tls_proxy,
            require_tls_on_lan=require_tls_on_lan,
        )


def configure_logging(level: str = "INFO") -> logging.Logger:
    """Configure structured logging for ARIS backend modules without leaking secrets."""
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logger = logging.getLogger("aris.backend")
    logger.setLevel(numeric_level)

    if not logger.handlers:
        handler = logging.StreamHandler()
        formatter = logging.Formatter(
            fmt="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    else:
        for handler in logger.handlers:
            handler.setLevel(numeric_level)

    logger.propagate = False
    return logger

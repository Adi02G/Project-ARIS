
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

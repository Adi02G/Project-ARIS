"""ARIS Phase 9.8 — Privacy, Sensitive Data Guards & Memory Wipe.

Centralized privacy boundary protecting persistent long-term memory storage
against credentials, authentication secrets, financial data, and government IDs.
"""

from dataclasses import dataclass
import logging
import re
from typing import Optional, Tuple

logger = logging.getLogger("ARIS.PrivacyGuard")


class PrivacyViolationError(ValueError):
    """Raised when a memory candidate violates sensitive data policies."""

    def __init__(self, category: str, key: str, reason: str):
        super().__init__(f"Memory candidate rejected by privacy guard: category='{category}', key='{key}', reason='{reason}'")
        self.category = category
        self.key = key
        self.reason = reason


@dataclass(frozen=True)
class PrivacyCheckResult:
    """Immutable result of a privacy validation check."""

    is_safe: bool
    reason: str = "safe"
    risk_level: str = "none"  # "none", "high"


class MemoryPrivacyGuard:
    """Centralized, deterministic privacy validator for long-term memory persistence.
    
    Inspects candidate category, key, and value to prevent high-risk secrets,
    authentication tokens, financial credentials, and government IDs from being
    persisted into long-term storage.
    """

    # -------------------------------------------------------------------------
    # SENSITIVE KEY PATTERNS
    # -------------------------------------------------------------------------

    # 1. Passwords and PINs
    _PASSWORD_KEY_RE = re.compile(
        r"\b(?:pass(?:word|wd|code|phrase)|secret[_\s-]?code|login[_\s-]?pass(?:word)?|user[_\s-]?pass(?:word)?|atm[_\s-]?pin|master[_\s-]?pin)\b",
        re.IGNORECASE,
    )

    # 2. API / Authentication Secrets
    _AUTH_KEY_RE = re.compile(
        r"\b(?:api[_\s-]?key|api[_\s-]?secret|access[_\s-]?token|bearer[_\s-]?token|auth[_\s-]?token|authorization|"
        r"private[_\s-]?key|client[_\s-]?secret|secret[_\s-]?key|oauth[_\s-]?secret|session[_\s-]?token|"
        r"jwt[_\s-]?token|refresh[_\s-]?token|secret[_\s-]?token)\b",
        re.IGNORECASE,
    )

    # 3. Financial Credentials
    _FINANCIAL_KEY_RE = re.compile(
        r"\b(?:credit[_\s-]?card|debit[_\s-]?card|cvv|cvc|cvv2|cvc2|card[_\s-]?number|bank[_\s-]?account(?:[_\s-]?number)?|"
        r"banking[_\s-]?password|card[_\s-]?pin|security[_\s-]?code)\b",
        re.IGNORECASE,
    )

    # 4. Government Identifiers
    _GOV_ID_KEY_RE = re.compile(
        r"\b(?:ssn|social[_\s-]?security(?:[_\s-]?number)?|aadhaar(?:[_\s-]?number)?|pan[_\s-]?number|"
        r"pan[_\s-]?card|passport[_\s-]?number)\b",
        re.IGNORECASE,
    )

    # -------------------------------------------------------------------------
    # SENSITIVE VALUE PATTERNS
    # -------------------------------------------------------------------------

    # Explicit inline password / PIN statements: "password is ...", "passwd = ...", "pin is 4829"
    _INLINE_PASSWORD_VAL_RE = re.compile(
        r"\b(?:password|passwd|passcode|passphrase)\s*(?:number\s*)?(?:is|:|=)\s*\S+|"
        r"\b(?:password|passwd|passcode|passphrase|pin)\s+(?:for|to)\s+[A-Za-z0-9_.-]+(?:\s+[A-Za-z0-9_.-]+){0,2}\s*(?:is|:|=)\s*\S+|"
        r"\bmy\s+(?:atm\s+|card\s+|bank\s+)?pin\s*(?:number\s*)?(?:is|:|=)\s*\S+|"
        r"\b(?:atm\s+)?pin\s*(?:number\s*)?(?:is|:|=)\s*\d{4,12}\b",
        re.IGNORECASE,
    )

    # API Keys / Token prefixes and structures:
    # sk_live_..., pk_test_..., api_..., key-..., ghp_... (GitHub), AKIA... (AWS), AIza... (Google),
    # inline labeled tokens (api_key=..., token: ... with token-like chars)
    _API_TOKEN_VAL_RE = re.compile(
        r"\b(?:sk|pk|api|key)[_\-](?:live|test|prod)?[_\-]?[a-zA-Z0-9_\-]{16,}\b|"
        r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{20,}\b|"
        r"\b(?:AKIA|ASIA)[0-9A-Z]{16,}\b|"
        r"\bAIza[0-9A-Za-z\-_]{35}\b|"
        r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b|"  # JWT
        r"\bbearer\s+[A-Za-z0-9_\-\.]{16,}\b|"  # Bearer token
        r"\b(?:api[_\s-]?key|api[_\s-]?secret|access[_\s-]?token|auth[_\s-]?token|secret[_\s-]?key|bearer[_\s-]?token)\s*(?:is|:|=)\s*(?=[A-Za-z0-9_\-\.]{8,}\b)(?=[A-Za-z0-9_\-\.]*(?:\d|[_-]))[A-Za-z0-9_\-\.]+\b",
        re.IGNORECASE,
    )

    # Private key PEM block
    _PRIVATE_KEY_PEM_RE = re.compile(
        r"-----BEGIN (?:[A-Z\s]+)?PRIVATE KEY-----",
        re.IGNORECASE,
    )

    # Credit card numbers:
    # 16 digits (Visa, Mastercard, Discover) formatted or raw, and 15 digits (Amex)
    _CREDIT_CARD_VAL_RE = re.compile(
        r"\b(?:\d{4}[ -]?){3}\d{4}\b|"  # 16 digits grouped
        r"\b3[47]\d{2}[ -]?\d{6}[ -]?\d{5}\b|"  # Amex 15 digits
        r"\b(?:4\d{15}|5[1-5]\d{14}|6(?:011|5\d{2})\d{12})\b"  # Unformatted 16 digits
    )

    # CVV / CVC in value
    _CVV_VAL_RE = re.compile(
        r"\b(?:cvv|cvc)\s*(?:is|:|=)?\s*\d{3,4}\b",
        re.IGNORECASE,
    )

    # Government IDs:
    # US SSN (XXX-XX-XXXX)
    _SSN_VAL_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")

    # Indian Aadhaar (XXXX XXXX XXXX or XXXX-XXXX-XXXX, plus raw 12 digits when key or text mentions aadhaar)
    _AADHAAR_FORMATTED_RE = re.compile(r"\b\d{4}[-\s]\d{4}[-\s]\d{4}\b")

    # Indian PAN (5 uppercase letters, 4 digits, 1 uppercase letter)
    _PAN_VAL_RE = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")
    _PAN_LABELED_RE = re.compile(
        r"\bpan\s*(?:number|card|id)?\s*(?:is|:|=)?\s*[A-Za-z]{5}[0-9]{4}[A-Za-z]\b",
        re.IGNORECASE,
    )

    # Passport format (1 letter + 7-8 digits)
    _PASSPORT_VAL_RE = re.compile(r"\b[A-Za-z][0-9]{7,8}\b")

    # -------------------------------------------------------------------------
    # VALIDATION LOGIC
    # -------------------------------------------------------------------------

    def validate_text(self, text: str) -> Tuple[bool, str]:
        """Validate free-form text (e.g., conversation messages) for embedded secrets.

        Inspects text content directly without requiring a separate key name.
        """
        val_clean = (text or "").strip()
        if not val_clean:
            return True, "safe"
        val_lower = val_clean.lower()

        if self._INLINE_PASSWORD_VAL_RE.search(val_clean):
            return False, "password_credential_rejected"

        if self._PRIVATE_KEY_PEM_RE.search(val_clean):
            return False, "private_key_rejected"

        if self._API_TOKEN_VAL_RE.search(val_clean):
            return False, "api_token_credential_rejected"

        for match in self._CREDIT_CARD_VAL_RE.finditer(val_clean):
            digits = re.sub(r"\D", "", match.group(0))
            if len(digits) in (15, 16):
                return False, "financial_credential_rejected"

        if self._CVV_VAL_RE.search(val_clean):
            return False, "financial_credential_rejected"

        if self._SSN_VAL_RE.search(val_clean):
            return False, "government_identifier_rejected"

        if self._AADHAAR_FORMATTED_RE.search(val_clean):
            return False, "government_identifier_rejected"

        if "aadhaar" in val_lower and re.search(r"\b\d{12}\b", val_clean):
            return False, "government_identifier_rejected"

        if self._PAN_VAL_RE.search(val_clean) or self._PAN_LABELED_RE.search(val_clean):
            return False, "government_identifier_rejected"

        return True, "safe"

    def validate(self, category: str, key: str, value: str) -> Tuple[bool, str]:
        """Validate whether a candidate memory is safe for long-term persistence.
        
        Args:
            category: Candidate category string.
            key: Candidate key string.
            value: Candidate declarative value string.
            
        Returns:
            Tuple[bool, str]: (is_safe, reason)
                              If is_safe is True, reason is 'safe'.
                              If False, reason indicates the rejection category.
        """
        cat_clean = (category or "").strip().lower()
        key_clean = (key or "").strip().lower()
        val_clean = (value or "").strip()

        # Check Category
        if cat_clean in ("password", "credentials", "secrets", "auth"):
            return False, "sensitive_category_rejected"

        # 1. Key-Based Checks
        if self._PASSWORD_KEY_RE.search(key_clean):
            return False, "password_credential_rejected"

        if self._AUTH_KEY_RE.search(key_clean):
            return False, "api_token_credential_rejected"

        if self._FINANCIAL_KEY_RE.search(key_clean):
            return False, "financial_credential_rejected"

        if self._GOV_ID_KEY_RE.search(key_clean):
            return False, "government_identifier_rejected"

        # 2. Value-Based Checks (Secrets embedded in values)
        val_safe, val_reason = self.validate_text(val_clean)
        if not val_safe:
            return False, val_reason

        # Check for standalone 3-4 digit CVV if key mentions cvv or cvc
        if "cvv" in key_clean or "cvc" in key_clean:
            if re.match(r"^\d{3,4}$", val_clean):
                return False, "financial_credential_rejected"

        if "aadhaar" in key_clean and re.match(r"^\d{12}$", val_clean):
            return False, "government_identifier_rejected"

        if "passport" in key_clean and self._PASSPORT_VAL_RE.search(val_clean):
            return False, "government_identifier_rejected"

        return True, "safe"

# ARIS Phase 9.8 Report: Privacy, Sensitive Data Guards & Memory Wipe

## 1. Objective
The goal of Phase 9.8 is to implement the authoritative privacy and persistence safety boundary for ARIS Memory, preventing credentials, authentication secrets, financial data, and government identifiers from being stored into long-term memory. Additionally, Phase 9.8 implements complete, deterministic memory wipe capabilities (`wipe_all_memories()`, category-specific memory clearing) while maintaining strict domain isolation between long-term memories and conversation history.

---

## 2. Memory Persistence Paths
All paths that create or modify a `MemoryEntry` were mapped across the codebase:
1. **Explicit Memory Directives**:
   - `Orchestrator._handle_memory_request()` → `MemoryManager.upsert_memory()`.
2. **Background Fact Extractor**:
   - `FactExtractor.process_turn()` → `MemoryManager.upsert_memory()`.
3. **Direct Programmatic Calls**:
   - `MemoryManager.remember()`
   - `MemoryManager.upsert_memory()`
   - `MemoryManager.update_memory()`

**Centralized Architectural Boundary**:
Rather than scattering ad-hoc checks, `MemoryManager` acts as the single authoritative persistence boundary. Every persistence method (`remember`, `upsert_memory`, `update_memory`) must pass through `MemoryPrivacyGuard` before touching the underlying `BaseMemoryStore` (SQLite or Mock).

```
User Input ───┬── Explicit Directive ───┐
              │                         ▼
              └── Background Extractor ─→ MemoryPrivacyGuard ──→ MemoryManager ──→ SQLite Store
                                                 │
                                                 ▼ (If Sensitive)
                                        PrivacyViolationError
                                                 │
                                                 ▼
                             "I can't save passwords or other
                              sensitive credentials as memory."
```

---

## 3. PrivacyGuard Architecture
Implemented in `memory/privacy_guard.py`:
- `MemoryPrivacyGuard`: Centralized deterministic validator.
- `PrivacyCheckResult`: Immutable check outcome `(is_safe: bool, reason: str, risk_level: str)`.
- `PrivacyViolationError`: Exception raised when sensitive candidates are rejected. Never contains the secret in its string representation.
- API: `validate(category: str, key: str, value: str) -> Tuple[bool, str]`.
  - Inspects category, key, and value.
  - Returns `(True, "safe")` or `(False, "<reason>")`.

---

## 4. Sensitive Data Categories
Conservative, high-precision detection covers:
1. **Passwords**:
   - Keys: `password`, `passwd`, `passcode`, `login_password`, `user_password`, `passphrase`, `atm_pin`.
   - Values: Statements assigning passwords (`password is ...`, `passwd = ...`).
2. **API & Authentication Secrets**:
   - Keys: `api_key`, `access_token`, `bearer_token`, `auth_token`, `client_secret`, `private_key`, `oauth_secret`, `session_token`, `jwt_token`.
   - Values:
     - API keys: `sk-live-...`, `pk_test-...`, `api-...`, `key-...`.
     - GitHub tokens: `ghp_...`, `gho_...`.
     - AWS Access Key IDs: `AKIA...`.
     - Google API keys: `AIza...`.
     - JWT tokens: `eyJ...`.
     - Bearer tokens: `Bearer ...`.
     - PEM private keys: `-----BEGIN RSA PRIVATE KEY-----`.
3. **Financial Credentials**:
   - Keys: `credit_card`, `debit_card`, `cvv`, `cvc`, `card_number`, `bank_account_number`, `banking_password`.
   - Values: 15/16-digit credit card sequences (formatted or unformatted Visa, Mastercard, Amex, Discover), CVV numbers.
4. **Government Identifiers**:
   - Keys: `ssn`, `social_security`, `aadhaar`, `pan_number`, `passport_number`.
   - Values: US SSN (`XXX-XX-XXXX`), Indian Aadhaar (`XXXX XXXX XXXX` or 12 digits), Indian PAN (`[A-Z]{5}[0-9]{4}[A-Z]`), Passport formats.

---

## 5. Detection Strategy
- **Deterministic Regex & Heuristics**: Lightweight execution without cloud or local LLM overhead (benchmark: **6.14 µs** per validation).
- **Dual Key & Value Inspection**: An innocent key (e.g. `key="favorite_color"`, `key="note"`) paired with a secret value (e.g. `value="sk-live-1234567890abcdef"`) is rejected.
- **Ordinary Information Preserved**:
  - Declarations like `"I have a bank account"`, `"I have a credit card"`, `"My password manager is open source"` do not contain credentials and pass safely.

---

## 6. MemoryManager Persistence Boundary
In `memory/memory_manager.py`:
- `remember()`, `upsert_memory()`, and `update_memory()` call `self._privacy_guard.validate(category, key, value)`.
- If unsafe, `logger.warning("Rejected sensitive memory candidate: category=%s, key=%s, reason=%s")` logs sanitized diagnostics and raises `PrivacyViolationError`.
- No row is inserted or modified in SQLite.
- Update protection: If an existing safe memory (`favorite_color=blue`) receives an invalid sensitive update (`favorite_color=sk-live-...`), the operation raises `PrivacyViolationError` and the existing stored value (`blue`) remains unchanged.

---

## 7. FactExtractor Integration
Defense-in-depth across layers:
1. `FactExtractor.extract_candidates_deterministic()` strips secret patterns.
2. `FactExtractor.validate_candidate()` validates against `MemoryPrivacyGuard`.
3. `FactExtractor.process_turn()` catches `PrivacyViolationError` if any secret bypasses extraction, preventing SQLite write.

---

## 8. Explicit Memory Protection
In `core/orchestrator.py`:
- When user says *"Remember my password is secret123"* or *"Remember that my API key is sk-..."*, `_handle_memory_request()` catches `PrivacyViolationError`.
- Natural spoken response:
  > *"I can't save passwords or other sensitive credentials as memory."*
- TTS Purity:
  - Secrets are NEVER echoed.
  - Zero regex matches, internal error codes, or database IDs reach Piper TTS.

---

## 9. Wipe Semantics & Domain Isolation
MemoryManager explicitly separates durable long-term memories from ephemeral conversation history:
1. **Specific Memory Deletion**:
   - `forget(memory_id: int) -> bool` removes a single entry.
2. **Category-Specific Deletion**:
   - `clear_memories(category="preference") -> int` wipes only preferences; profiles and facts remain intact.
3. **Full Long-Term Memory Wipe**:
   - `wipe_all_memories() -> int` permanently deletes all long-term memories in SQLite. Conversation history turns remain completely untouched.
4. **Conversation History Deletion**:
   - `clear_conversation() -> int` / `reset_memory()` deletes recent conversation turns. Durable long-term memories remain completely untouched.

---

## 10. User-Facing Wipe Commands
- *"Clear all my memories."* / *"Forget everything you remember about me."* / *"Delete all saved memories."*:
  - Executes `wipe_all_memories()`.
  - Response: *"I have cleared all your saved long-term memories."*
- *"Clear conversation."* / *"Reset memory."*:
  - Executes conversation reset, following existing project semantics.
  - Response: *"Okay, I have cleared our conversation history."*
- Restart persistence verified: Wiped memories remain wiped across SQLite store restarts.

---

## 11. Diagnostic Safety
All diagnostic logs and exception messages sanitize candidate values:
- **Never Logged**: Candidate values, secret strings, tokens, passwords.
- **Allowed in Diagnostics**: Category name, sanitized key name, standardized reason codes (`password_credential_rejected`, `api_token_credential_rejected`, `financial_credential_rejected`, `government_identifier_rejected`).

---

## 12. Performance Benchmark
Measured on Windows test environment:
- **Privacy validation latency**: **6.14 µs** (microseconds) per check.
- **Normal memory upsert latency**: **0.16 ms**.
- **Rejected sensitive memory latency**: **0.26 ms**.

---

## 13. Test Results
The test suite in `scratch/test_memory_privacy.py` verified 22 test cases across all privacy and wipe requirements:

| Test Group | Tests | Status |
| :--- | :---: | :---: |
| **Section A**: Allowed innocent memories | 1 | **PASS** |
| **Section B**: Password rejection | 1 | **PASS** |
| **Section C**: API & Auth token rejection | 1 | **PASS** |
| **Section D**: Financial credential rejection | 1 | **PASS** |
| **Section E**: Synthetic government ID rejection | 1 | **PASS** |
| **Section F**: Secret embedded in innocent value rejection | 1 | **PASS** |
| **Section G**: Direct MemoryManager bypass prevention (remember, upsert, update) | 4 | **PASS** |
| **Section H**: FactExtractor sensitive candidate protection | 1 | **PASS** |
| **Section J**: Category-specific memory clearing | 1 | **PASS** |
| **Section K**: Full long-term memory wipe (`wipe_all_memories`) | 1 | **PASS** |
| **Section L**: Conversation isolation when wiping memories | 1 | **PASS** |
| **Section M**: Reverse isolation when clearing conversation | 1 | **PASS** |
| **Section N**: Restart persistence after wipe | 1 | **PASS** |
| **Section O & P**: User-facing responses & TTS purity | 5 | **PASS** |
| **Section 16**: Privacy performance benchmark | 1 | **PASS** |
| **TOTAL** | **22 / 22** | **100% PASS** |

### Regression Suite Results:
- Full Memory Regression Suite (`test_memory_interface`, `test_sqlite_memory`, `test_memory_manager`, `test_orchestrator_memory_integration`, `test_memory_commands`, `test_fact_extraction`, `test_memory_privacy`): **174 / 174 PASS** (1.475s).
- Phase 7 Vision Camera Regression (`test_mock_camera.py`): **5 / 5 PASS**.
- Phase 8 Media Player Regression (`test_media_player.py`): **13 / 13 PASS**.

---

## 14. Architecture & Component Status Notes
- **Privacy Detection Boundary**: Privacy detection is heuristic and pattern-based; it does not claim to be mathematically complete for arbitrary steganographic secrets.
- **Vector Search & Embeddings**: Vector database and embeddings remain explicitly **DEFERRED**.
- **Task Planner**: Complex planning remains scheduled for future **Phase 10**.
- **Frozen Components**:
  - Phase 6 Audio Agent (`AudioAgent`): **STRICTLY FROZEN / UNTOUCHED**.
  - Phase 8 Media Agent (`MediaAgent`, `tools/media_player.py`): **STRICTLY FROZEN / UNTOUCHED**.
  - Vision Agent (`VisionAgent`): **UNTOUCHED**.

---

## 15. Phase 9.9 Readiness
Phase 9.8 is fully complete. Phase 9.9 will validate:
- Concurrency and thread safety under concurrent dialogue and extraction.
- End-to-end memory lifecycle stress testing.
- Persistence and stability across multi-session process restarts.

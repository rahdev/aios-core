# A5.3 — Schwab OAuth Refresh Token Persistence

## Goal

Fix the Schwab OAuth refresh token expiry bug. The daily pipeline (launchd 13:15 PST)
failed on 2026-04-10 because the refresh token in `.env` went stale after 7 days.

Root cause: `oauth_client.py` receives a new `refresh_token` in every successful token
refresh response but never saves it back to `.env`. Fix: persist it with `dotenv.set_key()`
after each successful refresh so the token chain self-renews on every pipeline run.

---

## Scope

**Primary:** `adapters/broker/schwab/oauth_client.py`
**Also:** `context/project_status.md` — A5.3 phase section + backlog cleanup
**No changes to:** `domain/`, `core_os/`, `schemas/`, `scripts/`

---

## Implementation

### 1. `adapters/broker/schwab/oauth_client.py`

Add `from pathlib import Path` and `import dotenv` imports.

Update `__init__` to accept `env_path: Path | None = None` and store as `self._env_path`.

Update `from_env()` to accept `env_path: Path | None = None`. Resolve default as:
`Path(__file__).resolve().parents[3] / ".env"` (repo root). Pass to `cls(...)`.

Update `_refresh_access_token()` — after setting `self._access_token` and `self._token_expires_at`,
add:
```python
if "refresh_token" in data and self._env_path and self._env_path.exists():
    self._refresh_token = data["refresh_token"]
    dotenv.set_key(str(self._env_path), "SCHWAB_REFRESH_TOKEN", data["refresh_token"])
```

### 2. Tests

Add `tests/adapters/broker/schwab/test_oauth_client.py` (create file + `__init__.py` if needed).

Test: mock the POST to TOKEN_URL to return `{"access_token": "new_acc", "refresh_token": "new_ref", "expires_in": 1800}`.
Assert `dotenv.set_key` is called with the env path and `"new_ref"`.
Assert `client._refresh_token == "new_ref"`.

Also test that if response has no `refresh_token`, `set_key` is NOT called (no error).

### 3. `context/project_status.md`

Add A5.3 phase section (COMPLETE).

Update `## Backlog (sequenced)` section:
- Strike through: WF12, WF13, WF14 (all COMPLETE)
- Strike through: A5 (COMPLETE)  
- A6 ← next up

---

## Acceptance Criteria

Before running `/pr`, check off every AC that can be verified by reading the code or
running tests. Only leave `[ ]` for ACs that require a live Schwab API call or human
spot-check of the `.env` file.

- [ ] `_refresh_access_token()` calls `dotenv.set_key()` when response includes `refresh_token`
- [ ] New `env_path` param wired through `__init__` and `from_env()`
- [ ] Unit test: mock token endpoint → verify `.env` updated with new refresh token
- [ ] Unit test: no `refresh_token` in response → `set_key` not called
- [ ] `pytest -q` passes (all existing + new tests)
- [ ] Career docs updated (5 files)
- [ ] A5.3 phase section added and marked COMPLETE in `context/project_status.md`
- [ ] Backlog section updated (WF12–14 + A5 struck; A6 ← next up)

---

## Commit Plan

1. `fix(a5.3): persist Schwab refresh token to .env after each successful refresh`
2. `test(a5.3): add unit tests for OAuth refresh token persistence`
3. `docs: career docs and COMPLETE for A5.3`

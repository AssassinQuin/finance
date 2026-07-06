## Security Review

**Verdict**: PASS-WITH-FINDINGS

This is a CLI tool for personal finance data on a local DB — no multi-user auth surface, no PII handled. Severity calibrated accordingly: the only MAJOR is a small log-injection / wildcard edge case; everything else is LOW/INFO.

### Findings (sorted: critical > high > medium > low > info)

#### [MAJOR] S-001: ILIKE / similarity wildcards in user query not escaped
- **File**: `fcli/core/stores/asset_master.py:153-154`
- **Vulnerability**: OWASP A03 (Injection variant — not a code-exec SQLi, but input-meta-character injection into a SQL pattern)
- **Attack scenario**: User runs `fcli watchlist add %` or `fcli watchlist add _`. The code builds `ilike_contains = f"%{query}%"` and `ilike_prefix = f"{query}%"` and passes them as `$4`/`$5`. Because `%` and `_` are SQL LIKE wildcards, `add %` matches EVERY row in asset_master (up to LIMIT 30) and `add _` matches any single-char name. This is a functional/security correctness bug: a user typing a literal underscore (common in tickers like `BRK_B`) gets wrong results, and an adversarial user can force a full-scan match that bypasses the relevance scoring. Not exploitable beyond returning wrong/extra search rows (the value still goes through a parameterized `$4`, so no SQL escape is possible — this is NOT a classic SQLi).
- **Fix**: Escape LIKE meta-characters before interpolation. asyncpg/Postgres convention:
  ```python
  from str import replace
  escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
  ilike_contains = f"%{escaped}%"
  ilike_prefix = f"{escaped}%"
  # then in SQL use: ILIKE $4 ESCAPE '\'  (or rely on default backslash escape)
  ```
  Also consider: the same escaped value should be used for `similarity()` is NOT affected (similarity treats `%`/`_` literally), so only the ILIKE branches need escaping. Note the SQL in `_SEARCH_SQL` does not declare an ESCAPE clause — either add `ESCAPE '\'` or use the default (Postgres default LIKE escape is backslash when `standard_conforming_strings` is on, which is the modern default).
- **Severity rationale**: MAJOR because ticker `_` is a real-world input and wrong results are a user-trust issue; not BLOCKER because no data leak beyond what the user could already query, and no code execution.

#### [LOW] S-002: No upper bound on `limit` from CLI → service → store
- **File**: `fcli/services/asset_search_service.py:58`, `fcli/commands/watchlist.py:125`
- **Vulnerability**: OWASP A04 (Insecure Design — missing input cap)
- **Attack scenario**: CLI does not pass limit explicitly (defaults to 30 in service), but the service signature `search(limit: int = 30)` is a public API. A future caller (or test) could pass `limit=10_000_000` forcing a large result set from DB. The eastmoney branch does cap at 50 (`max(1, min(int(limit), 50))` at `eastmoney_suggest_source.py:57`) — good. The DB branch has no cap.
- **Fix**: In `AssetMasterStore.search`, clamp: `limit = max(1, min(int(limit), 100))`. Cheap defense-in-depth.

#### [LOW] S-003: Log injection via user keyword (newline spoofing)
- **File**: `fcli/services/asset_search_service.py:81,90,92`; `fcli/core/stores/asset_master.py:173`; `fcli/services/scrapers/eastmoney_suggest_source.py:63`
- **Vulnerability**: OWASP A09 (Log Injection)
- **Attack scenario**: User runs `fcli watchlist add $'\n[ERROR] fake system message'`. The query is logged via `logger.warning(f"... {query!r}: {e}")`. The `!r` repr already escapes non-printables in CPython (`'\n'` becomes `\\n` in the repr), so this is largely mitigated — but only because the code happened to use `!r`. The eastmoney logger at line 63 uses `%s` formatting (NOT repr): `logger.warning("eastmoney suggest HTTP 失败 (keyword=%s): %s", keyword, e)` — if keyword contains a literal newline, it lands verbatim in the log.
- **Fix**: Either consistently use `!r` for all user-derived log fields, or sanitize keyword at entry (strip control chars: `re.sub(r'[\x00-\x1f\x7f]', '', keyword)`). Low severity because logs are local files, but it's a cheap fix and helps future grep/diff tools.

#### [LOW] S-004: `set_limit(0.15)` executed as raw SQL with no parameter — benign but flagged
- **File**: `fcli/core/stores/asset_master.py:157`
- **Vulnerability**: OWASP A03 (defense-in-depth)
- **Attack scenario**: None currently — `0.15` is a hardcoded literal, not user input. Flagging only to confirm it was audited: `Database.execute("SELECT set_limit(0.15)")` is a session-local GUC, safe. If this is ever refactored to take a tunable threshold, the threshold MUST be passed as `$1`, not interpolated.
- **Fix**: No action required. INFO-level note.

#### [INFO] S-005: Eastmoney token is a public static value — confirmed acceptable
- **File**: `fcli/services/scrapers/eastmoney_suggest_source.py:33`
- **Vulnerability**: None (verified)
- **Note**: `SUGGEST_TOKEN = "D43BF722C8E33BDC906FB84D85E326E8"` is hardcoded. Per researcher note in design.md §4.2 and eastmoney's own public JS bundles, this token is shared by all eastmoney web clients (search bar on eastmoney.com) and is NOT a user credential. It is not user-specific, not rotation-sensitive, and the endpoint is unauthenticated public search. Acceptable to ship as-is. (If eastmoney ever changes it, the failure mode is a clean `[]` return — handled by R12 fallback.)

#### [INFO] S-006: HTTPS enforced, SSRF not possible
- **File**: `fcli/services/scrapers/eastmoney_suggest_source.py:32,61`
- **Vulnerability**: None (OWASP A10 SSRF — verified not present)
- **Note**: `SUGGEST_URL` is a hardcoded `https://` constant. User keyword goes into `params={"input": keyword}` (query string) — aiohttp URL-encodes it. The user CANNOT influence the host or path. No path traversal possible (`../../admin` would just be a weird search term sent as `?input=../../admin`, returned as no-match by eastmoney). PASS.

#### [INFO] S-007: HTTP timeout + retry already configured
- **File**: `fcli/infra/http_client.py:61,101,125`
- **Vulnerability**: None (DoS protection verified)
- **Note**: HttpClient sets `aiohttp.ClientTimeout(total=config.http.total_timeout or 30)` plus per-request timeout override. Concurrency capped by `asyncio.Semaphore(config.http.max_concurrent or 10)`. Retries bounded by `max_retries`. The eastmoney call inherits these. The only gap is no explicit response-size cap (a malicious server could return a 100MB JSON body), but the response is parsed via `json.loads` which will OOM rather than corrupt state — and the trust model is "we're calling a known public API". Acceptable.

### Things checked (passed)
- **SQL parameterization** — every user-influenced value in `asset_master.py` flows through asyncpg `$1..$6` bind parameters. No f-string SQL. `funds_type` and `markets` filters use `ANY($2::text[])` / `ANY($3::text[])` — still parameterized as arrays. PASS (modulo S-001 wildcard escaping).
- **No new dependencies** — `git diff` on requirements.txt / pyproject.toml shows only a pytest config line added (`asyncio_default_test_loop_scope`), no new packages. `akshare`, `aiohttp`, `pydantic` all pre-existing. PASS (OWASP A08/A06 clear).
- **No new auth surface** — CLI local tool, eastmoney endpoint is public unauthenticated, akshare scrapes public data. PASS.
- **PII handling** — asset_master stores only public ticker codes/names (stock/fund names are public reference data, not PII). Watchlist stores user's selected codes (pre-existing behavior, unchanged). No PII introduced. PASS (GDPR/CCPA N/A).
- **No code execution sinks** — grep for `eval|exec|os.system|subprocess.call.*shell=True|innerHTML|dangerouslySetInnerHTML` in all 6 files: zero hits. PASS.
- **Error handling (R12)** — eastmoney failures → `logger.warning` + `return []` (not swallowed silently; surfaced to caller who decides). Refresh failures → `-1` in result dict, explicit. Unknown code path now raises `AssetNotFoundError` instead of silently succeeding (fixes pre-existing R12 violation noted in design §9.1). PASS.
- **Secret in URL** — token appears in URL query string (not header), but it's a public static value (S-005). Not logged in full URL form anywhere (only `keyword` and exception type are logged). PASS.
- **MktNum / Classify parsing** — `_classify_to_type_market` uses explicit allowlist pattern; unknown values → `(None, None)` → item dropped. No injection vector (values are only used to construct Pydantic models with enum validation). PASS.

### Things NOT in scope
- **Postgres connection auth / TLS** — DB runs locally in Docker per CLAUDE.md; connection security is infrastructure concern, not this diff.
- **akshare supply chain** — akshare is pre-existing dep, no version pin change in this diff. Running `pip-audit` would be a separate maintenance task.
- **Migration SQL file** (`data/migrations/20260702_01_asset_master.sql`) — not provided in the files-to-review list; assuming standard CREATE TABLE. Would re-review if asked.
- **pytest tests under tests/** — not in review scope per task brief.
- **CLI argument injection via Typer** — Typer/Click handle shell escaping; out of scope for code diff review.


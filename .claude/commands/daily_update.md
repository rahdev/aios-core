# /daily_update — Run the daily journal update pipeline

Backs up the workbook, imports fills (Schwab API if credentials are configured,
TOS CSV fallback otherwise), derives trades, and updates the dashboard.

No flags. Import path is selected automatically based on environment.

---

## Steps

### 1. Detect import path

Run the following to check if Schwab credentials are configured:

```bash
python -c "import os; from dotenv import load_dotenv; load_dotenv(); print('schwab' if os.getenv('SCHWAB_CLIENT_ID') else 'csv')"
```

**If output is `schwab`:** Schwab API path is active. Skip to step 2 — no CSV file needed.

**If output is `csv`:** CSV fallback path. Check that `data/input/raw_export.csv` exists.
If the file is missing, **stop immediately** with:
```
Error: SCHWAB_CLIENT_ID is not set and data/input/raw_export.csv was not found.

To fix:
  Option A (recommended): Configure Schwab API credentials in .env
    SCHWAB_CLIENT_ID=<from developer.schwab.com>
    SCHWAB_CLIENT_SECRET=<from developer.schwab.com>
    SCHWAB_REFRESH_TOKEN=<from scripts/schwab_auth.py one-time setup>

  Option B: Place the TOS account statement CSV at data/input/raw_export.csv
    then re-run /daily_update
```

### 2. Run the pipeline

**Schwab path:**
```
python scripts/run_daily_update.py
```

**CSV path:**
```
python scripts/run_daily_update.py --csv data/input/raw_export.csv
```

Run the appropriate command. Print all output as it arrives.

### 3. Report summary

After the command completes, print a brief summary:
- Exit code (0 = success, non-zero = failure)
- Import path used (Schwab API or CSV fallback)
- Fills added / skipped counts (parse from `[2/3] Import —` line in output)
- Trades derived count (parse from `[3/3] Derive —` line in output)
- Backup file location (parse from `[1/3] Backup —` line in output)
- If exit code is non-zero: print the full stderr and stop.

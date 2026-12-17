---
name: test-citybus-tracker
description: >-
  Automates syntax checks, unit tests, live Flask server smoke tests, and local startup
  for the City Bus Route Tracking & Alert System. Use when the user asks to test, verify,
  smoke-check, or run the City Bus Tracker application.
---

# Test & Verify City Bus Route Tracking & Alert System

Follow this automated runbook whenever the user wants to test or verify the project.

## Automated Full Verification

Run the single verification script from the workspace root:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\verify_project.ps1
```

This script automatically:
1. Selects `.venv\Scripts\python.exe` if present, otherwise `C:\Users\hites_k9dutuf\AppData\Local\Python\bin\python.exe`.
2. Compiles `app.py`, `config.py`, `services`, `scripts`, and `tests`.
3. Runs `python -m unittest discover -s tests -v` (covering all routes, auth, validation, Andhra Pradesh routes, travel history, and simulated GPS APIs).
4. Runs `scripts/smoke_test.py` to boot the Flask server, verify HTTP 200 on all public pages, verify `/api/routes` and `/api/buses?simulate=1`, sign in with `demo@citybus.local` / `Demo@1234`, and verify `/dashboard`, `/tracking`, `/history`, and `/profile`.

## Start the App for Interactive Browser Testing

To launch the local server on port `5000`:

```powershell
& "C:\Users\hites_k9dutuf\AppData\Local\Python\bin\python.exe" app.py
```

- Local URL: `http://127.0.0.1:5000`
- Demo Credentials: `demo@citybus.local` / `Demo@1234`

## Validation Checklist

Confirm all of the following before reporting success:
- `unittest` reports `OK` with 0 failures/errors.
- `smoke_test.py` prints `[PASS]` for public routes, APIs, demo login, and protected routes.

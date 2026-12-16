# Locked dependencies for CI

Every `pip install` in `.github/workflows/` installs from one of these files with
`--require-hashes`, so a CI run can only get the exact files recorded here (OpenSSF Scorecard's
Pinned-Dependencies check). kunji itself is then installed with `--no-deps`.

| File | Used for | Source |
|---|---|---|
| `runtime.txt` | kunji's own dependencies | `pyproject.toml` `[project.dependencies]` |
| `dev.txt` | dependencies plus the `dev` extra (tests, lint, PyInstaller) | `pyproject.toml` `[dev]` |
| `lint.txt`, `build.txt`, `audit.txt`, `sbom.txt`, `downloads.txt`, `fuzz.txt` | single CI tools | the matching `.in` file |

Dependabot keeps them up to date. After changing `pyproject.toml` or an `.in` file, regenerate:

```bash
python scripts/lock_requirements.py
```

Users don't need these files: `pip install kunji` still uses the ranges in `pyproject.toml`.

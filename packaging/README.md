# Packaging

| Channel | How | Users install with |
| --- | --- | --- |
| Installer | `install.sh` / `install.ps1` at the repo root; published on the website by `pages.yml` and attached to every GitHub Release | `curl -fsSL https://kunji.iamsuraj.me/install.sh \| sh` / `irm https://kunji.iamsuraj.me/install.ps1 \| iex` |
| PyPI | Automatic: `.github/workflows/release.yml` on a `v*` tag | `pip install kunji` |
| GitHub Releases | Automatic: Windows, Linux and macOS binaries + `SHA256SUMS.txt` | download |
| winget | `wingetcreate` with the release `.exe` (see `winget/`) | `winget install testwithsuraj.kunji` |
| Scoop | Copy `scoop/kunji.json` into a `scoop-bucket` repo | `scoop bucket add kunji https://github.com/testwithsuraj/scoop-bucket` then `scoop install kunji` |
| Homebrew | Copy `homebrew/kunji.rb` into a `homebrew-tap` repo (see `homebrew/README.md`) | `brew install testwithsuraj/tap/kunji` |

Build a binary locally:

```bash
python -m pip install -e ".[dev]"
pyinstaller packaging/kunji.spec --noconfirm --clean
./dist/kunji --version
```

## Releasing a new version

1. Set the new version in `src/kunji/__init__.py` (e.g. `__version__ = "0.2.0"`).
2. Add `## [0.2.0] - YYYY-MM-DD` to `CHANGELOG.md` — that section becomes the release notes.
3. Commit and push to `main`.
4. GitHub → Actions → **Release** → **Review deployments** → `pypi` → **Approve and deploy**.

The workflow then publishes to PyPI, creates the `v0.2.0` tag and the GitHub Release with
the downloads. Pushing to `main` without changing the version never releases anything.

### macOS binary

`kunji-macos-arm64` is built by the `binaries-macos` job in `release.yml` and tested by the
`macos-latest` entry in the `ci.yml` test matrix. Both are non-blocking (`continue-on-error`)
because GitHub's Mac machines are sometimes unavailable ("job was not acquired by Runner"),
which once blocked a PyPI release. If the Mac build fails, the release is published without it.
The binary is unsigned; users get past Gatekeeper as described in the install docs. Signing and
notarisation are future work.

### Testing the release workflow on a fork

PyPI publishing and the public GitHub Release only run in `testwithsuraj/kunji`. On a fork,
push a tag matching `__version__` (`v0.1.4` today) that does not exist yet and has a
CHANGELOG section, or run Actions → Release → Run workflow on that tag. Running it on a branch
skips every build if the version's tag already exists. The binaries are built,
and the files plus `SHA256SUMS.txt` are uploaded as the `release-files` artifact.

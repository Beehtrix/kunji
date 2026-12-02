# Homebrew formula

`kunji.rb` installs kunji from its PyPI source release into a private Python virtualenv, the
way Homebrew packages Python apps (`Language::Python::Virtualenv`). One `resource` block per
Python dependency pins the sdist url and sha256.

Some packages come from Homebrew formulae instead of `resource` blocks, because they need
Rust or C to build: `cryptography` (with `cffi`, `pycparser`), `pydantic` (with
`pydantic-core`, `annotated-types`, `typing-extensions`, `typing-inspection`) and `certifi`.
`jeepney` and `secretstorage` are only used by Linuxbrew (keyring's Linux backend); macOS
installs them but never imports them.

## Create the tap (one time)

1. Create the GitHub repository `testwithsuraj/homebrew-tap` (the `homebrew-` prefix is
   required; users then say `testwithsuraj/tap`).
2. Add `Formula/kunji.rb` with the contents of this `kunji.rb`, and push.
3. Users install with `brew install testwithsuraj/tap/kunji`.

## Update the formula after a release

The release must already be on PyPI.

```bash
python scripts/update_homebrew_formula.py          # newest PyPI release
python scripts/update_homebrew_formula.py 0.2.0    # or a specific one
```

The script needs `uv` and network access to PyPI. It rewrites the url, sha256 and all
resource blocks, and publishes nothing. Review the diff, then copy the file into the tap.

If a new dependency needs Rust or C to build, add it as a `depends_on` formula and to `SKIP`
in the script. Check how `homebrew-core` packages it first.

## Test it

On a Mac (or Linuxbrew), from the repo root:

```bash
brew tap-new "$USER/local"
cp packaging/homebrew/kunji.rb "$(brew --repository "$USER/local")/Formula/"
brew install --build-from-source "$USER/local/kunji"
brew test "$USER/local/kunji"
brew audit --strict --new "$USER/local/kunji"
```

`brew install` and `brew test` take a path-based formula only on older Homebrew; current
Homebrew requires the formula to be in a tap, hence the local tap.

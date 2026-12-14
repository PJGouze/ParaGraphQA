# Installation and verification

ParaGraphQA 0.1.9 requires CPython 3.12.3. Qualification used Linux x86-64 and two fresh environments outside the checkout. Both installed from local hash-verified wheels. The synthetic tutorial reproduced the frozen summary and Explorer passed the tested local AppTest and Firefox workflows. Public acquisition and external-user validation remain pending.

Obtain the ParaGraphQA wheel and its SHA-256 from the approved release materials when available. Run these commands from the source bundle, or use absolute paths for its documentation and the wheel.

## Standard online installation

In a fresh environment, install the locally obtained project wheel. Pip resolves dependencies from the configured index. Choose one profile.

```bash
python3.12 -m venv .venv-online
. .venv-online/bin/activate
wheel=/absolute/path/to/paragraphqa-0.1.9-py3-none-any.whl
python -m pip install "$wheel"                 # core
# python -m pip install "${wheel}[explorer]"    # Explorer instead of core
python -m pip check
paragraphqa --help
```

This procedure resolves transitive dependencies at installation time. The tested combination is documented in the locks below.

## Reproduce the hash-locked environment

Choose [core](core-requirements.txt) or [Explorer](explorer-requirements.txt). These dependency-only locks preserve the exact Linux x86-64 dependency pins and hashes from 17-H.4. Obtain the matching complete lock from the release materials alongside the wheel. The complete lock additionally pins the final project wheel. It is shipped separately from the sdist so the wheel digest does not depend on a file that embeds it. The release materials contain no third-party wheels.

Place the verified project wheel in a fresh wheelhouse. Where network access is permitted, the proposed acquisition step below uses the configured package index for dependencies. Use the dependency-only lock for acquisition and the complete lock for offline installation. Verify source and license notices for the exact acquired bytes. If a pinned hash is unavailable, stop and record the affected requirement.

```bash
python3.12 -m venv .venv-locked
. .venv-locked/bin/activate
deps="$PWD/docs/core-requirements.txt"          # or explorer-requirements.txt
lock=/absolute/path/to/locks/core-requirements.txt
wheelhouse=/absolute/path/to/verified-wheelhouse
python -m pip --isolated download --only-binary=:all: --require-hashes \
  --dest "$wheelhouse" -r "$deps"
```

The acquisition command awaits verification against a public source. If an authorized verified wheelhouse is already available, proceed directly to the offline step.

```bash
python -m pip --isolated --disable-pip-version-check install \
  --no-index --only-binary=:all: --find-links "$wheelhouse" \
  --require-hashes -r "$lock"
python -m pip check
python -I -c 'import paragraphqa; print(paragraphqa.__version__, paragraphqa.__file__)'
paragraphqa --help
```

Verify version 0.1.9 and an import path inside the new environment. Use the complete lock issued for these exact distribution bytes. See [interfaces](INTERFACES.md) for the local Explorer and API.

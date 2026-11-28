# Release review and publishing

## Prepare a local review bundle

Use a Python environment with the project and the `build` package installed. Create the wheel, source distribution and dependency wheelhouse before disconnecting. Keep the wheelhouse and distributions outside Git.

```powershell
python -m unittest discover -s tests -v
python -m aiwh references --check
python -m build --outdir dist
python -m pip download --only-binary=:all: --dest .package-wheels "PyYAML>=6.0.3,<7"
$wheel = (Get-ChildItem dist/*.whl -File).FullName
$sdist = (Get-ChildItem dist/*.tar.gz -File).FullName
python scripts/Verify-Package.py --wheel $wheel --sdist $sdist --wheelhouse .package-wheels
Get-FileHash -Algorithm SHA256 -LiteralPath $wheel, $sdist
```

Use a fresh output directory with one artifact per format. The verifier checks allowed archive members against source bytes and runs an offline installation in a temporary environment outside the checkout. The review bundle contains the wheel, the source distribution, the dependency wheels for the target Windows and Python versions, and SHA-256 checksums. Include the interpreter version and the verifier result in the review notes.

## Install offline

On Windows, point `$wheel` and `$wheelhouse` at the reviewed bundle. The chosen interpreter must meet the [supported Python floor](COMPATIBILITY.md).

```powershell
$reviewEnv = Join-Path ([System.IO.Path]::GetTempPath()) ('aiwh-review-' + [guid]::NewGuid())
python -m venv $reviewEnv
$reviewPython = Join-Path $reviewEnv 'Scripts/python.exe'
& $reviewPython -I -m pip install --no-index --find-links $wheelhouse $wheel
& $reviewPython -I -m aiwh doctor
```

## Upgrade and rollback

1. Back up the target project's `.ai-workbench` directory and your private catalog outside the repository. Retain the previous wheel and its dependency wheelhouse.
2. Install the new wheel in a separate environment. Use `aiwh resume PROJECT --dry-run` to check continuity and `aiwh init PROJECT --agent AGENT --dry-run` to inspect changes to managed files.
3. Review the output, then apply the intended command. Resume can migrate older private state to the current schema. Inspect the new handoff before switching environments. See the [migration contract](COMPATIBILITY.md).
4. For a package rollback, use the previous environment or reinstall the previous wheel. Use the saved private-state backup when it is needed by the old version. To undo a managed installation, preview `aiwh managed remove PROJECT --dry-run` before applying removal. The command preserves private handoffs and reports modified managed files as conflicts.

After an interrupted managed write, rerun the intended mutating command to trigger journal recovery. Review any reported conflict before intervening. Keep private bookmarks, stars, handoffs and credentials out of release artifacts and commits.

## Publication gates

### `0.4.0rc1` checklist

- [x] Record the candidate version in `pyproject.toml` and `CHANGELOG.md`.
- [x] Verify the candidate wheel, source archive, checksums and installed lifecycle on Windows with Python 3.10, 3.12 and 3.14. See the [compatibility matrix](COMPATIBILITY.md#windows-candidate-matrix).
- [x] Verify the release workflow rejects prerelease tags and stable tags that disagree with the package version. A stable matching tag passes the local gate test.
- [ ] Review the candidate and resolve or explicitly defer the open pilot and adapter checks. Verify hosted CI for the intended release revision.
- [ ] Compare the installed package version with the version declared in the reviewed `pyproject.toml`.
- [ ] Select the stable release version, align `pyproject.toml` and `CHANGELOG.md`, rebuild artifacts and repeat verification on that revision.
- [ ] Verify that the stable tag points to the reviewed commit on `main` before pushing it, including when reusing an existing local tag.
- [ ] Obtain explicit authorization, review the staged allowlist, and create the publication commit and tag.

`scripts/Publish-GitHub.ps1` performs the authorized repository push and tag. The GitHub release workflow checks the tag and verifies packages before creating a release. Candidate review uses local files and requires no tag.

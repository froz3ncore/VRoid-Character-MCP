# Contributing / 参与贡献

English, 简体中文 and 繁體中文 are welcome. Use the [issue chooser](https://github.com/froz3ncore/VRoid-Character-MCP/issues/new/choose) for bugs, feature requests and independent beta feedback. Include the project version, commit if known, and steps or an anonymized report for the affected workflow. `tools/doctor.py --lab <lab>` reports the project version and identifies the Studio build without opening Studio.

For a pull request, describe the user-visible result and link any issue. When a change touches native behavior, record the exact Studio build, variant, session mode and actual results for the changed workflow. Use a disposable lab and a shareable fixture. If a tool is added or its schema changes, run the [tool contract procedure](tools/TOOLS.md) and describe any caller-visible changes in the changelog.

## Version policy / 版本规则

Every update to `main`, including documentation-only changes, gets a higher version. A pull request can contain several commits for one version. If another update lands first, bring the PR up to date and advance the version again. 每次合入 `main` 都要递增版本，包括仅修改文档的更新。一次合入可包含多个提交，共用一个版本。

| Update / 更新 | Python | npm agent and Git tag |
|---|---|---|
| Development snapshot / 开发快照 | `0.5.0.dev2` | `0.5.0-dev.2` (no release tag required) |
| Release candidate / 发布候选 | `0.5.0rc1` | `0.5.0-rc.1` / `v0.5.0-rc.1` |
| Stable release / 正式版 | `0.5.0` | `0.5.0` / `v0.5.0` |
| Development after stable / 正式版之后继续开发 | `0.5.1.dev0` | `0.5.1-dev.0` (no release tag required) |

Use an increasing development or RC counter within the same release. Select a new target version when the release scope changes. Read the [release roadmap](docs/release.md) before assigning a candidate or stable version.

1. Set the Python version in `pyproject.toml` and `vroid_mcp/__init__.py`. The latter is exposed in MCP initialization and the doctor report.
2. Set the corresponding npm version in `package.json` and in both top-level and root-package entries of `package-lock.json`. Preserve dependency pins for a version-only update.
3. Update the version line in all three READMEs and add a dated top entry to [CHANGELOG.md](CHANGELOG.md). Keep dated acceptance records tied to the revision they tested.
4. Regenerate the tool reference and source manifest, then run the version and offline checks.

```powershell
$python = '.\.venv\Scripts\python.exe'
& $python tools/gen_tool_docs.py
& $python tools/source_manifest.py --write
& $python tools/check_version.py --base origin/main
powershell -NoProfile -ExecutionPolicy Bypass -File tools\run_checks.ps1 -Manifest
```

Use a current `origin/main` when comparing an update that is about to land. GitHub Actions compares pull requests targeting `main` with their base, and pushes to `main` with the previous revision. For a local checkout or source archive alone, `tools/check_version.py` verifies metadata without a Git base. The native results and independently tested workflows belong in the PR or the release evidence.

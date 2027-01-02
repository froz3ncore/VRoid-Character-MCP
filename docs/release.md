# Release roadmap / 发布路线

Development snapshots are available from `main`. The proposed first stable GitHub Release for this repository is `v0.5.0`. Compatibility is limited to the Windows x64 builds admitted by the [Studio fingerprint list](../vroid_mcp/supported_builds.py). See [GitHub Releases](https://github.com/froz3ncore/VRoid-Character-MCP/releases) for published downloads.

`main` 提供开发快照。首个正式版拟定为 `v0.5.0`，已有历史实机记录可供复测，候选版仍需完成原生回归和两份独立外测。候选版验收通过后即可发正式版，发布日期取决于这些结果。[支持范围与既有证据](../SCOPE.md)

## Release criteria / 发布条件

| Milestone / 里程碑 | Evidence / 验收证据 |
|---|---|
| `v0.5.0-rc.1` prerelease / 候选版 | Run Windows Python 3.10 and 3.12 CI on the candidate revision. Install from its source archive, run `doctor`, and connect via stdio. Run the project-owned [public sample](../PUBLIC_SAMPLE.md) and representative [native regression cases](../REGRESSION.md) in disposable copies of admitted 2.14.0 and standalone 2.16.0 builds. Verify save and cold reopen, XWear/XRoid and VRM export on the tested workflows. Include targeted checks for native hair editing, texture entry, and attached-session recovery. |
| `v0.5.0` stable / 正式版 | Collect two passing [independent beta records](../BETA_TESTING.md) for the candidate, with saved output observations. Resolve reproducible clean-install blockers and risks to existing saves in the supported workflows. Repeat affected checks after fixes. Document supported builds, tested M00 coverage, unfinished skirt collision, and optional Blender workflows in the release notes. |

候选版需要对应提交的 Windows 双版本 CI、源码压缩包安装、两种受支持 VRoid 构建的代表性实机回归。正式版还需要至少两份独立外测通过记录，支持范围内的安装阻断和存档风险须解决。测试范围以报告中的构建、角色类型、会话模式和用例为准。[外测步骤](../BETA_TESTING.md) · [故障恢复](../RECOVERY.md)

## Publish / 发布操作

1. Freeze the candidate commit with its synced version and changelog. Run `tools/check_version.py --tag v0.5.0-rc.1` from that source tree and verify the commit's Windows CI. Publish that tag as a GitHub prerelease with the quick start, supported builds and [beta form](https://github.com/froz3ncore/VRoid-Character-MCP/issues/new?template=beta-testing.yml).
2. Collect evidence against the candidate commit. Use the next RC number if additional fixes are needed. When ready, set the final version to `0.5.0`, regenerate the reference and manifest, rerun CI and check `tools/check_version.py --tag v0.5.0`. Recheck startup and MCP initialization from the final archive.
3. Publish the stable GitHub Release from the verified commit. Link the changelog, install steps, compatibility and recovery instructions. Offer the tagged source archive. Studio binaries, private profiles and character assets stay out of the release.

The supported installation uses the complete project source with Python and npm dependencies. Follow the [quick start](../README.md#quick-start) on the selected tag. For the candidate or stable archive, start at the extracted project root and then follow the steps after cloning.

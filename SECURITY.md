# Security

The Windows installer stores product state under `%LOCALAPPDATA%\LocalAICenter-Alpha`. Service settings and generated credentials stay on the dedicated Ubuntu filesystem, outside the Git checkout. Service listeners bind or publish to loopback. Docker commands use the dedicated Linux socket and an installation-specific Compose project ID. The product user belongs to the Docker group inside the dedicated distro. Docker access is equivalent to root access within that distro. Keep the Docker socket private and use workspace-write for routine Codex tasks.

Codex uses workspace-write sandboxing and on-request approval by default. The full-filesystem option requires an explicit decision in Settings. Keep approval prompts enabled. The two Codex modes have different private state directories. Use the official login flow for OpenAI.

A localhost-bound service can still be reached by users and applications on the same computer. Keep the first Open WebUI account protected. MCP grants tool access to the selected installation's workspace. Limit that workspace to files you are willing to expose to local clients. Snapshots and logs can contain private data and should be handled accordingly.

Verify release ZIP hashes before opening the installer. Report a suspected leak or security issue privately to the repository maintainer.

Program updates are opt-in. A configured HTTPS feed is a trust anchor for its release ZIP digest. Redirects are refused. A local SHA256 sidecar protects integrity and should be verified against a trusted source. Update checks archive paths, file digests and the runtime schema before activating a separate program directory. This build does not impose a publisher signing key or ship a default feed.

On the Linux filesystem the installer restricts the data directory to the product user, and the stack and snapshot commands use a private umask. Backups saved to Windows inherit Windows directory permissions. Keep snapshots and their checksum sidecars in an ACL-protected folder.

Build 3 pins the CPU PyTorch wheel digest, Kokoro assets to an upstream revision, and the Silero package to a SHA256. Silero's publisher package contains executable model code. Only the expected package is opened. Dependencies fetched during provisioning also depend on the integrity of their upstream repositories and release channels.

If GitHub displays **Security → Report a vulnerability**, use it for confidential reports.

# Security

The Windows installer stores product state under `%LOCALAPPDATA%\LocalAICenter-Alpha`. Service settings and generated credentials stay on the dedicated Ubuntu filesystem, outside the Git checkout. Service listeners bind or publish to loopback. Docker commands use the dedicated Linux socket and an installation-specific Compose project ID.

Codex uses workspace-write sandboxing and on-request approval by default. The full-filesystem option requires an explicit decision in Settings. Keep approval prompts enabled. The two Codex modes have different private state directories. Use the official login flow for OpenAI.

A localhost-bound service can still be reached by users and applications on the same computer. Keep the first Open WebUI account protected. MCP grants tool access to the selected installation's workspace. Limit that workspace to files you are willing to expose to local clients. Snapshots and logs can contain private data and should be handled accordingly.

Verify release ZIP hashes before opening the installer. Report a suspected leak or security issue privately to the repository maintainer.

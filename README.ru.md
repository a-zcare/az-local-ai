# Local AI Center

Local AI Center устанавливает инструменты локального ИИ на Windows 11 x64 с WSL2. Версия **v0.1.0-alpha** использует собственный дистрибутив Ubuntu 24.04, каталог данных и сохранённый набор портов.

[English](README.md) · [Установка](INSTALL.md) · [Диагностика](TROUBLESHOOTING.md) · [Безопасность](SECURITY.md)

Скачайте ZIP и файл SHA256, проверьте контрольную сумму, распакуйте архив и дважды нажмите **Install-LocalAI.cmd**. Выберите профиль и отметьте нужные компоненты.

| Профиль | Основные компоненты |
| --- | --- |
| Lite | Ollama и Open WebUI |
| Standard | Lite, SearXNG и Qdrant |
| Developer | Standard, оба режима Codex, Aider, Continue, Playwright, LiteLLM и MCP |
| Creative | Standard, ComfyUI, Whisper, Silero и Kokoro |
| Full | Developer и Creative, а также n8n, PaddleOCR и Docling |
| Custom | Ручной выбор компонентов |

AI Teacher можно добавить в любой профиль. Это набор навыков для Codex. Если GitHub требует авторизацию, укажите доступный локальный клон. Codex GPT использует официальный вход OpenAI. Codex Qwen работает с локальным Ollama и использует отдельный каталог Codex.

Для Ollama доступны Auto, GPU и CPU. Auto проверяет инференс NVIDIA CUDA в WSL2 и при необходимости переключается на CPU. При наличии только AMD или Intel сборка использует CPU. ComfyUI может использовать CUDA в WSL. Генерация видео экспериментальная и требует модели Wan. Сборка ZIP из чистого Git-коммита выполняется командой `python3 release/package.py`.

[Результаты проверок и ограничения релиза](RELEASE_READINESS.md).

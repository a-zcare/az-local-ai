# Local AI Center

Local AI Center устанавливает инструменты локального ИИ на Windows 11 x64 с WSL2. Версия **v0.1.0-alpha build 3** использует собственный дистрибутив Ubuntu 24.04, каталог данных и сохранённый набор портов.

[English](README.md) · [Установка](INSTALL.md) · [Частые вопросы](FAQ.md) · [Диагностика](TROUBLESHOOTING.md) · [Безопасность](SECURITY.md)

Скачайте ZIP и файл SHA256, проверьте контрольную сумму, распакуйте архив и дважды нажмите **Install-LocalAI.cmd**. Выберите профиль и отметьте нужные компоненты.

| Профиль | Основные компоненты |
| --- | --- |
| Lite | Ollama и Open WebUI |
| Standard | Lite, SearXNG и Qdrant |
| Developer | Standard, оба режима Codex, Aider, Continue, Playwright, LiteLLM и MCP |
| Creative | Standard, ComfyUI, Whisper, Silero и Kokoro |
| Full | Developer и Creative, а также n8n, PaddleOCR и Docling |
| Custom | Ручной выбор компонентов |

[AZ Agent Kit](https://github.com/a-zcare/az-agent-kit) можно добавить в любой профиль через **AI Teacher**. Укажите в установщике локальный Git-клон. Для клонирования приватного источника потребуется доступ. Codex GPT использует официальный вход OpenAI. Codex Qwen работает с локальным Ollama и использует отдельный каталог Codex.

Для Ollama доступны Auto, GPU и CPU. Auto проверяет инференс NVIDIA CUDA в WSL2 и при необходимости переключается на CPU. При наличии только AMD или Intel сборка использует CPU. ComfyUI может использовать CUDA в WSL. Генерация видео экспериментальная и требует модели Wan. Сборка ZIP из чистого Git-коммита выполняется командой `python3 release/package.py`.

[Результаты проверок и ограничения релиза](RELEASE_READINESS.md).

## Требования и установка

Минимум для установщика — Windows 11 x64, включённая аппаратная виртуализация, WSL2 и 8 ГиБ ОЗУ. Для VHD нужен локальный несъёмный диск NTFS. Для Standard выделите от 20 ГиБ, для Creative от 45 ГиБ и дополнительное место под модели. Для SDXL каталог требует 16 ГиБ ОЗУ и 6 ГиБ VRAM, для экспериментального Wan — 24 ГиБ ОЗУ и 8 ГиБ VRAM.

1. Сравните вывод `Get-FileHash .\Local-AI-Center-v0.1.0-alpha-build.3-Windows-WSL2.zip -Algorithm SHA256` с файлом SHA256 из доверенного источника.
2. Распакуйте ZIP, запустите **Install-LocalAI.cmd**, выберите профиль и каталоги. Если установщик запросит перезагрузку, войдите в ту же учётную запись и сохраните распакованный пакет до завершения установки.
3. Откройте ярлык **Local AI Center Alpha**. Для Open WebUI нажмите **Start AI** и зарегистрируйте локальную учётную запись.

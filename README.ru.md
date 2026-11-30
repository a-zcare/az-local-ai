# AZ AI Center 3.0

Лаунчер для Windows запускает Claude Code, Codex и локальный Qwen через Ollama. Он открывает агента в папке проекта, переключается при исчерпании лимита, хранит очередь задач и управляет локальными сервисами.

[English](README.md) · [Скачать v3.0.0](https://github.com/a-zcare/az-local-ai/releases/tag/v3.0.0) · [История изменений](CHANGELOG.md) · [Лицензии](THIRD_PARTY_LICENSES.md)

![Окно AZ AI Center 3.0 с кнопками сервисов, агентов и очереди в тестовой сессии](docs/az-ai-center-3.png)

## Установка

Нужны Windows 11, WSL2 с доступом к Windows PowerShell, Git, Python 3.10+ и tmux. Для установки WSL выполните `wsl --install` в Windows PowerShell. В Ubuntu или Debian установите зависимости командой `sudo apt update && sudo apt install -y git python3 tmux`. [Установка WSL](https://learn.microsoft.com/windows/wsl/install)

Выполните одну команду **внутри выбранного дистрибутива WSL2**:

```bash
git clone --branch v3.0.0 --depth 1 https://github.com/a-zcare/az-local-ai.git "$HOME/az-ai-center-src" && bash "$HOME/az-ai-center-src/install.sh"
```

Можно скачать ZIP с исходниками установщика и файл SHA256 со страницы релиза. Рядом с архивом выполните `sha256sum -c AZ-AI-Center-v3.0.0-source.zip.sha256`, распакуйте ZIP и запустите `bash install.sh` в распакованной папке. Команда `bash install.sh --check` проверяет требования перед установкой.

Установщик собирает EXE и создаёт ярлыки на рабочем столе и в меню «Пуск». Откройте **AZ AI Center** ярлыком или запустите `%LOCALAPPDATA%\AZ AI Center\AZ AI Center.exe` через Проводник вне песочницы агента. Окно использует дистрибутив WSL, из которого запустили установку. Для CLI в текущей сессии выполните `export PATH="$HOME/.local/bin:$PATH"`.

## Первый запуск, агенты и AUTO

1. Установите в WSL один или оба облачных агента и войдите в аккаунт. Для Claude Code выполните `curl -fsSL https://claude.ai/install.sh | bash` и `claude auth login`. Для Codex с Node.js/npm выполните `npm install -g @openai/codex` и `codex login`. [Claude Code](https://code.claude.com/docs/en/setup) · [Codex CLI](https://developers.openai.com/codex/cli)
2. Откройте **Auth and limits** или выполните `az-agents auth`. Выберите папку проекта кнопкой **Folder…**, затем агента или **AUTO**.
3. Для обычной работы оставьте **Full rights** выключенным. Отмечайте **Allow Qwen for this task** для задач, которые можно передать локальной модели.

AUTO использует порядок из **Agent settings**. По умолчанию это Claude, Codex, затем Qwen, если он включён и доступен. При переключении агенты продолжают работу по `.az/HANDOFF.md` проекта. Команда `az-agents limits` показывает известное локальное состояние и срок повтора. До первой попытки состояние может быть неизвестно. Дополнительные сведения о квоте доступны у провайдера.

## Очередь и Agent Kit

**Queue and logs** открывает runner в tmux, показывает состояние и журналы и позволяет поставить очередь на паузу, продолжить её или повторить задачу. Установщик создаёт `~/az-runner` с каталогами pending, done, failed, logs и state. Чтобы запустить очередь, выберите **Start / attach**. Чтобы закончить текущую попытку и поставить очередь на паузу, выберите **Pause after active attempt**. [Формат задачи и справочник CLI](agents/README.md)

**AI Skills / Agent Kit** позволяет добавить Git-источник или локальную папку, выбрать навыки для проекта и управлять своими навыками. Git-источник закрепляется на проверенном коммите после проверки лицензии. Ознакомьтесь с инструкциями навыка перед применением. [Agent Kit](https://github.com/a-zcare/az-agent-kit) · [Управление источниками](agents/README.md#ai-skills--agent-kit)

## Локальный стек ИИ (необязательно)

Облачные агенты работают без локального стека. Для Qwen установите и запустите Ollama в выбранном WSL, выполните `ollama pull qwen3.5:9b`, включите **Local AI** и выберите **Codex Qwen** или разрешите Qwen для AUTO. Для этого режима требуется CLI Codex. [Ollama для Linux](https://docs.ollama.com/linux)

- Для Open WebUI, n8n, SearXNG и Qdrant установите Linux Docker Engine с Compose v2 в WSL и проверьте `docker info` от своего пользователя. Выполните `az-agents stack init`, затем используйте кнопки сервисов. Open WebUI подключается к Ollama через сеть Linux-хоста и слушает loopback. [Установка Docker Engine](https://docs.docker.com/engine/install/ubuntu/)
- Для LiteLLM и MCP на Ubuntu/Debian установите `python3-venv`. Для каталога по умолчанию выполните `cd ~/local-ai && python3 -m venv tools-env`. Для LiteLLM выполните `tools-env/bin/pip install 'litellm[proxy]'`. Для MCP выполните `tools-env/bin/pip install mcpo mcp-server-time`. Пример инструмента MCP показывает время. Запускайте сервис кнопкой в окне. [LiteLLM](https://github.com/BerriAI/litellm) · [MCPO](https://github.com/open-webui/mcpo)
- Для ComfyUI выполните ручную установку для Linux в `~/local-ai/ComfyUI`, создав окружение Python в `ComfyUI/.venv`. Подходящую модель скачайте отдельно. Нажмите **ComfyUI - Images**. [Установка ComfyUI](https://docs.comfy.org/installation/manual_install)

Каталог по умолчанию — `~/local-ai`. Чтобы изменить путь для CLI и окна, задайте `AZ_STACK_DIR="$HOME/my-local-stack"` в `~/.config/az-agents/config` (или в `XDG_CONFIG_HOME`) перед инициализацией. Используйте этот же каталог для ручной установки компонентов. Инициализация создаёт ключи в закрытых локальных файлах и прекращается, если каталог уже содержит файлы. Существующий совместимый Compose-стек можно использовать как есть. Оставляйте сервисы на loopback и включайте ключи в резервную копию данных.

Прежний **Install-LocalAI.cmd** относится к стеку 0.1.0-alpha с отдельным дистрибутивом WSL. Профили и средства обновления описаны в [руководстве alpha](INSTALL.md). Для лаунчера 3.0 используйте инструкцию выше.

## Обновление и удаление

Закройте AZ AI Center через меню в трее. Запустите `bash install.sh` из проверенного релиза. Настройки агентов, навыки, очередь, настройки Windows и данные стека сохраняются. Для отката повторите установку предыдущего релиза. При обновлении Windows-файлы программы копируются в резервную папку внутри каталога приложения.

В WSL запустите `az-agents uninstall` или выполните `bash install.sh --uninstall` из исходников установки. Удаляются CLI, Windows-файлы программы и соответствующие ярлыки. Настройки, очередь и её скрипты, журналы, исходники и локальный стек остаются на диске.

## Частые вопросы

- **Кнопка просит установить сервис.** Выполните команду или откройте инструкцию из сообщения. Сведения о работе сервисов доступны в **System Status** и **Server Logs**.
- **Окно не запускается.** Закройте запущенную копию, повторите установку в нужном WSL2 и откройте EXE через Проводник Windows.
- **Агент требует входа или ждёт.** Выполните `az-agents auth` в WSL и при необходимости войдите командой провайдера. Время повтора после исчерпания лимита видно в состоянии runner.
- **Какие системы поддерживаются?** Окно 3.0 рассчитано на Windows 11 с WSL2. WSL1 и самостоятельное окно Linux выходят за рамки релиза. Локальные сервисы используют фиксированные порты localhost и требуют установки своих сред выполнения.

**Предпросмотр: AZ AI Center (new).** Новый веб-лаунчер для Windows и Linux доступен в [launcher/web](launcher/web/README.md). Он ставится рядом с прежним окном командой `launcher/web/install.sh` и не меняет его.

## Аккаунты в веб-лаунчере

Раздел **Аккаунты** показывает вход в CLI, права токена GitHub, локальные модели Ollama и
состояние ключей API. Кнопки входа и выхода открывают терминал в том же дистрибутиве WSL
или сеансе Linux. [Хранение ключей и настройка провайдеров](launcher/web/README.md#accounts)

## Runner в веб-лаунчере

В разделе **Очереди** можно выбрать runner, управлять очередью, читать живой журнал и смотреть
записанные время и лимиты. Мастер **Новая задача** показывает Markdown-файл перед записью в
`pending/`. Вкладки **Планы** и **Сценарии** показывают этапы перед подтверждением. Раздел можно
открыть отдельным окном из бокового меню. [Настройки и источники данных Runner](launcher/web/README.md#runner)

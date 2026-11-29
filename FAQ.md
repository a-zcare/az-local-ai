# FAQ

**Does every component run offline?** Local inference works once the required assets are cached. Setup, first-time model downloads, Web Search and Codex GPT need network access. Codex GPT uses OpenAI sign-in.

**Where are my files?** The installer shows the Windows program directory and WSL data path separately. The launcher opens the configured workspace. Keep the WSL distro and its VHD when upgrading. Back up snapshots and model files as described in the installation guide.

**Why does Auto say CPU?** Auto uses CPU when it cannot start the NVIDIA path or validate GPU inference. Check the effective backend using Status. See the compute troubleshooting guide before retrying. AMD and Intel use CPU in this build.

**How do I query a local document?** In Open WebUI, sign in, select an Ollama chat model, attach a text file and wait for indexing. Ask a question whose answer is only in that file and inspect the returned source. Standard uses Qdrant. If indexing fails, check that Ollama has `bge-m3:latest` and that Qdrant is running.

**Which voices are available?** Use `en` for Kokoro or `ru` for Silero Aidar. The first synthesis needs network access to download model assets. Silero v4 uses CC BY-NC 4.0. See the third-party notices for details.

**Can I try Wan?** Yes, from Video Studio after downloading the Wan pack. Wan is experimental. See the model catalogue for memory requirements and stop other model workloads before testing.

# Частые вопросы

**Нужен ли интернет?** Для установки, начальной загрузки моделей, веб-поиска и Codex GPT. Локальные модели работают после загрузки.

**Как задать вопрос о документе?** Войдите в Open WebUI, выберите модель Ollama, приложите текстовый файл и дождитесь индексации. Задайте вопрос по тексту и проверьте источник под ответом. Standard использует Qdrant и эмбеддинги `bge-m3:latest`.

**Как выбрать русский голос?** Выберите `ru` в Voice Studio. Это Silero Aidar с лицензией CC BY-NC 4.0. Для английского выберите `en` (Kokoro).

**Где хранятся данные?** Рабочие файлы и состояние сервисов хранятся в выбранном каталоге данных WSL. Перед обновлением создайте снимок и отдельно сохраните нужные модели. Порядок восстановления описан в INSTALL.md.

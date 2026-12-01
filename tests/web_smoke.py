#!/usr/bin/env python3
"""Playwright smoke test of the web launcher UI (opening, navigation, languages, layout).

Needs Python Playwright with Chromium (`pip install playwright && playwright install chromium`
in a separate venv). It starts its own server on a free 127.0.0.1 port with a temporary
config directory, so ui.json and the token of the real installation are not touched.
Status data is real: it comes from `az-agents status --json` for the current user.

    python tests/web_smoke.py --out DIR      screenshots and results.json go to DIR
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import secrets
import subprocess
import sys
import tempfile
import time

from playwright.sync_api import sync_playwright
os.environ.setdefault("AZ_NO_DESKTOP_LAUNCH", "1")  # never open VS Code, terminals or Explorer during tests

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "launcher/web/server.py"
BROWSER_HOST = "launcher.az-ai.localhost"
SECTIONS = ["home", "chat", "images", "agents", "runner", "schedule", "decisions", "skills", "models", "services", "accounts", "setup", "doctor", "backups", "profiles", "updates", "settings"]
LABELS = {
    "en": ["Home", "Chat", "Images", "Agents", "Task queues", "Schedule", "Decisions", "Skills", "Models", "Services", "Accounts", "Setup", "Doctor", "Backups", "Profiles", "Updates", "Settings"],
    "ru": ["Главная", "Чат", "Картинки", "Агенты", "Очереди", "Расписание", "Решения", "Навыки", "Модели", "Сервисы", "Аккаунты", "Установка", "Доктор", "Резервные копии", "Профили", "Обновления", "Настройки"],
}

LAYOUT_JS = """() => {
  const box = (node) => { const r = node.getBoundingClientRect(); return {x: r.left, y: r.top, r: r.right, b: r.bottom, w: r.width, h: r.height}; };
  const vw = innerWidth, vh = innerHeight, problems = [];
  const inside = (name, a, outer) => {
    if (a.w === 0 && a.h === 0) return;
    if (a.x < outer.x - 0.5 || a.y < outer.y - 0.5 || a.r > outer.r + 0.5 || a.b > outer.b + 0.5)
      problems.push(`${name} outside ${JSON.stringify(outer)}: ${JSON.stringify(a)}`);
  };
  const overlap = (n1, a, n2, b) => {
    if (a.w && b.w && a.x < b.r - 0.5 && b.x < a.r - 0.5 && a.y < b.b - 0.5 && b.y < a.b - 0.5)
      problems.push(`${n1} overlaps ${n2}`);
  };
  const view = {x: 0, y: 0, r: vw, b: vh};
  if (document.documentElement.scrollWidth > vw + 1) problems.push(`horizontal scroll ${document.documentElement.scrollWidth}>${vw}`);
  if (document.documentElement.scrollHeight > vh + 1) problems.push(`page scroll ${document.documentElement.scrollHeight}>${vh}`);
  const top = box(document.getElementById('topbar')), side = box(document.getElementById('sidebar')), main = box(document.getElementById('content'));
  for (const [n, b] of [['topbar', top], ['sidebar', side], ['content', main]]) inside(n, b, view);
  overlap('topbar', top, 'sidebar', side); overlap('topbar', top, 'content', main); overlap('sidebar', side, 'content', main);
  if (main.h < 120) problems.push(`content too small: ${main.h}`);
  const topParts = [...document.querySelectorAll('#topbar .brand, #topbar .status-group, #topbar .actions')].map(box);
  topParts.forEach((p, i) => { inside(`topbar part ${i}`, p, top); topParts.slice(i + 1).forEach((q, j) => overlap(`topbar part ${i}`, p, `topbar part ${i + j + 1}`, q)); });
  const buttons = [...document.querySelectorAll('#topbar .btn')].map(box);
  buttons.forEach((p, i) => buttons.slice(i + 1).forEach((q, j) => overlap(`button ${i}`, p, `button ${i + j + 1}`, q)));
  document.querySelectorAll('#topbar .chip').forEach((c, i) => inside(`chip ${i}`, box(c), top));
  const navOuter = side;
  document.querySelectorAll('.nav-item').forEach((item, i) => {
    const b = box(item);
    if (getComputedStyle(document.getElementById('sidebar')).overflowX !== 'auto') inside(`nav ${i}`, b, navOuter);
    const label = item.querySelector('.nav-label');
    if (label && label.offsetParent && label.scrollWidth > label.clientWidth + 1) problems.push(`nav label ${i} truncated`);
  });
  document.querySelectorAll('#content .card').forEach((c, i) => { const b = box(c); if (b.r > main.r + 0.5) problems.push(`card ${i} wider than content`); });
  document.querySelectorAll('#topbar .btn').forEach((b, i) => { if (b.scrollWidth > b.clientWidth + 1) problems.push(`button ${i} text clipped`); });
  return problems;
}"""


def start_server(env):
    proc = subprocess.Popen([sys.executable, SERVER, "serve", "--port", "0"], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    info = Path(env["XDG_CONFIG_HOME"]) / "az-agents/ui-server.json"
    for _ in range(100):
        if info.is_file():
            break
        time.sleep(0.1)
    port = json.loads(info.read_text())["port"]
    token = (Path(env["XDG_CONFIG_HOME"]) / "az-agents/ui-token").read_text().strip()
    return proc, port, token


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(prefix="az-web-smoke-"))
    config = temp / "config"
    (config / "az-agents").mkdir(parents=True)
    real = Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config")) / "az-agents/config"
    if real.is_file():  # same agent switches as the real installation, read-only copy
        shutil.copy(real, config / "az-agents/config")
    env = dict(os.environ, HOME=str(temp), XDG_CONFIG_HOME=str(config), XDG_DATA_HOME=str(temp / "data"), XDG_STATE_HOME=str(temp / "state"))
    env["RUNNER_HOME"] = env["RUNNER_HOMES"] = str(temp / "runner")
    for name in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN",
                 "GH_CONFIG_DIR", "CODEX_HOME", "CLAUDE_CONFIG_DIR"):
        env.pop(name, None)
    env["AZ_LOG_DIR"] = str(temp / "logs")
    user_bins = str(Path.home() / ".local/bin")
    env["PATH"] = os.pathsep.join((env.get("PATH", ""), user_bins))
    proc, port, token = start_server(env)
    results, failures = [], []

    def check(name, ok, detail=""):
        results.append({"check": name, "ok": bool(ok), "detail": detail})
        if not ok:
            failures.append(f"{name}: {detail}")

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for width, height, dpr in ((1280, 800, 1), (1280, 800, 1.5), (1920, 1080, 1), (1920, 1080, 1.5)):
                tag = f"{width}x{height}@{int(dpr * 100)}%"
                # bypass_csp only lets the test harness evaluate its own checks; the app runs under CSP below.
                context = browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=dpr,
                                              bypass_csp=True)
                page = context.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
                page.goto(f"http://{BROWSER_HOST}:{port}/?token={token}")
                check(f"{tag} token removed from address", "token" not in page.url, page.url.split("?")[0])
                page.wait_for_selector("#services-chips .chip:not(.muted)", timeout=30000)
                page.get_by_text("GitHub CLI", exact=True).first.wait_for(timeout=30000)
                check(f"{tag} real status in top bar", page.locator("#agents-chips .chip").count() >= 3,
                      page.locator("#topbar").inner_text().replace("\n", " ")[:200])
                page.locator(".nav-item[data-section='settings'] .nav-link").click()
                if page.locator("#set-scale").input_value() != str(dpr):
                    page.locator("#set-scale").fill(str(dpr))
                    page.locator("#set-scale").dispatch_event("change")
                page.wait_for_function(f"getComputedStyle(document.documentElement).fontSize === '{15 * dpr:g}px'")
                for lang in ("en", "ru"):
                    if lang == "ru":
                        page.locator(".nav-link").nth(SECTIONS.index("settings")).click()
                        page.select_option("#set-lang", "ru")
                        page.wait_for_function("document.documentElement.lang === 'ru'")
                    labels = page.locator(".nav-label").all_inner_texts()
                    check(f"{tag} {lang} menu labels", labels == LABELS[lang], str(labels))
                    for index, section in enumerate(SECTIONS):
                        page.locator(".nav-link").nth(index).click()
                        page.wait_for_function(f"document.body.dataset.section === '{section}'")
                        title = page.locator("#section-title").inner_text()
                        active = page.locator(".nav-item.active").get_attribute("data-section")
                        body = page.locator("#section-body").inner_text().strip()
                        check(f"{tag} {lang} open {section}", title == LABELS[lang][index] and active == section and body,
                              title)
                        if section in ("chat", "images", "settings") or (lang == "en" and dpr == 1):
                            page.screenshot(path=args.out / f"{section}-{lang}-{tag}.png")
                        problems = page.evaluate(LAYOUT_JS)
                        check(f"{tag} {lang} {section} layout", not problems, "; ".join(problems[:5]))
                    if dpr == 1 and width == 1280:
                        page.locator(".nav-link").first.click()
                        page.wait_for_function("document.body.dataset.section === 'home'")
                        page.screenshot(path=args.out / f"home-{lang}-{width}x{height}.png")
                page.locator(".nav-link").nth(SECTIONS.index("settings")).click()
                page.select_option("#set-lang", "en")
                page.wait_for_function("document.documentElement.lang === 'en'")
                check(f"{tag} no script errors", not errors, "; ".join(errors[:3]))
                context.close()

            # Theme, interface scale, adaptive widths and a separate window.
            # The app itself under the real Content-Security-Policy: no violations, no script errors.
            context = browser.new_context(viewport={"width": 1280, "height": 800})
            page = context.new_page()
            csp_errors = []
            def record_console(message):
                expected = (message.location["url"].endswith(("/api/updates/apply", "/api/doctor/fix", "/api/backups/restore"))
                            and "400" in message.text)
                if message.type == "error" and not expected:
                    csp_errors.append(message.text)

            page.on("console", record_console)
            page.on("pageerror", lambda error: csp_errors.append(str(error)))
            page.goto(f"http://{BROWSER_HOST}:{port}/?token={token}")
            page.wait_for_selector("#services-chips .chip:not(.muted)", timeout=30000)
            for index in range(len(SECTIONS)):
                page.locator(".nav-link").nth(index).click()
            page.locator(".nav-link").nth(SECTIONS.index("settings")).click()
            page.wait_for_selector("#set-theme")
            # Service availability is exercised deterministically with loopback fixtures,
            # independent of whatever stack is running on the host.
            actual = page.request.get(f"http://{BROWSER_HOST}:{port}/api/status").json()

            def service_status(route):
                for service in actual["services"]:
                    if service["id"] in ("open-webui", "comfyui"):
                        service.update(state="ready", up=True)
                route.fulfill(json=actual)

            page.route("**/api/status", service_status)
            for section, media_port, title in (("chat", 3001, "Open WebUI"), ("images", 8190, "ComfyUI")):
                page.route(f"http://apps.az-ai.localhost:{media_port}/**",
                           lambda route: route.fulfill(content_type="text/html", body="<title>Fixture</title><p>Embedded fixture</p>"))
                page.locator(f".nav-item[data-section='{section}'] .nav-link").click()
                page.locator(f"iframe[title='{title}']").wait_for()
                embedded = page.frame_locator(f"iframe[title='{title}']").get_by_text("Embedded fixture")
                embedded.wait_for(state="visible")
                check(f"{section} embeds its ready service", embedded.is_visible())
                check(f"{section} opens separately", page.locator("#media-open").get_attribute("href") ==
                      f"http://apps.az-ai.localhost:{media_port}")
                page.screenshot(path=args.out / f"{section}-ready-fixture.png")
            page.unroute("**/api/status", service_status)
            session = {"phase": None}

            def session_action(route):
                session["phase"] = "stopped" if route.request.url.endswith("/stop-all") else None
                route.fulfill(json={"ok": True, **session})

            page.route("**/api/session", lambda route: route.fulfill(json=session))
            page.route("**/api/stop-all", session_action)
            page.route("**/api/resume-all", session_action)
            page.once("dialog", lambda dialog: dialog.accept())
            page.locator("#btn-stop-all").click()
            page.locator("#btn-resume-all:enabled").wait_for()
            check("stop presents a saved session and disables runner pause",
                  page.locator("#session-state").inner_text() == "Session saved" and
                  page.locator("#btn-pause").is_disabled())
            page.locator("#btn-resume-all").click()
            page.locator("#btn-stop-all:enabled").wait_for()
            check("resume returns to the initial controls", page.locator("#btn-resume-all").is_disabled())
            setup_calls = []
            setup_rows = [
                {"id": "wsl", "state": "missing", "status": "missing", "action": "install",
                 "optional": False, "source": "https://learn.microsoft.com/windows/wsl/install", "details": {}},
                {"id": "codex", "state": "warning", "status": "signed-out", "action": "connect",
                 "optional": False, "source": "https://github.com/openai/codex", "details": {}},
                {"id": "kit", "state": "ok", "status": "ready", "action": None,
                 "optional": False, "source": "https://github.com/a-zcare/az-agent-kit", "details": {}},
            ]

            def setup_fixture(route):
                action = route.request.url.rsplit("/", 1)[1]
                if action == "check":
                    route.fulfill(json={"steps": setup_rows, "resume": "wsl"})
                    return
                body = route.request.post_data_json
                setup_calls.append((action, body))
                if action == "run":
                    route.fulfill(json={"opened": True})
                    return
                is_wsl = body["step"] == "wsl"
                command = "wsl --install -d Ubuntu" if is_wsl else "codex login"
                route.fulfill(json={**body, "admin": is_wsl, "command": command, "approval": "a" * 64})

            page.route("**/api/setup/*", setup_fixture)
            page.locator(".nav-item[data-section='setup'] .nav-link").click()
            wsl = page.locator("[data-step='wsl']")
            wsl.get_by_role("button", name="Show command").click()
            dialog = page.get_by_role("dialog", name="Windows and Ubuntu (WSL 2)")
            dialog.wait_for()
            approve = dialog.get_by_role("button", name="Confirm and open terminal", include_hidden=True)
            check("Setup lists ready, missing and warning states",
                  page.locator("#setup-list [data-state]").all_text_contents() == ["✘ Missing", "⚠ Sign-in required", "✔ Ready"])
            check("Setup previews the WSL command and requires administrator acknowledgement",
                  dialog.locator("pre").inner_text() == "wsl --install -d Ubuntu" and approve.is_hidden() and approve.is_disabled())
            page.keyboard.press("Escape")
            check("Setup cancellation does not launch a terminal",
                  not dialog.is_visible() and not any(action == "run" for action, _ in setup_calls))
            wsl.get_by_role("button", name="Install", exact=True).click()
            dialog.get_by_role("checkbox").check()
            approve.click()
            page.get_by_text("Terminal opened.", exact=False).wait_for()
            check("Setup forwards the confirmed plan", setup_calls[-1] ==
                  ("run", {"step": "wsl", "action": "install", "approval": "a" * 64, "admin": True}))
            page.locator("[data-step='codex']").get_by_role("button", name="Connect").click()
            check("Setup previews the Codex login command", page.get_by_role("dialog").locator("pre").inner_text() == "codex login")
            page.keyboard.press("Escape")
            wsl.get_by_role("button", name="Check", exact=True).click()
            wsl.wait_for()
            page.set_viewport_size({"width": 480, "height": 720})
            wsl.get_by_role("button", name="Show command").click()
            dialog.wait_for()
            box = dialog.bounding_box()
            check("Setup command remains readable in the narrow launcher window",
                  box is not None and box["x"] >= 0 and box["x"] + box["width"] <= 480
                  and dialog.locator("pre").inner_text() == "wsl --install -d Ubuntu")
            page.keyboard.press("Escape")
            page.screenshot(path=args.out / "setup-fixture.png")
            update_calls = []
            release_notes = "Changes in the launcher\n" + "A" * 320 + "\n<em>Plain text</em>"

            def update_fixture(route):
                action = route.request.url.rsplit("/", 1)[1]
                update_calls.append((action, route.request.method, route.request.post_data_json))
                if action == "list":
                    route.fulfill(json={"status": "ready", "installed": "v3.0.1", "versions": [
                        {"id": "runtime.active", "version": "v3.0.1", "active": True},
                        {"id": "runtime.old", "version": "0.1.0-22", "active": False},
                    ]})
                elif action == "check":
                    route.fulfill(json={"status": "available", "latest": "v3.0.10", "notes": release_notes})
                elif action == "apply":
                    route.fulfill(status=400, json={"error": "checksum"})
                else:
                    route.fulfill(json={"status": "rolled-back", "installed": "0.1.0-22", "restart_required": True})

            page.route("**/api/updates/*", update_fixture)
            page.locator(".nav-item[data-section='updates'] .nav-link").click()
            check_button = page.get_by_role("button", name="Check for updates")
            page.locator("#updates-installed").filter(has_text="v3.0.1").wait_for()
            check("Updates opens with only a local version list", update_calls == [("list", "GET", None)])
            check_button.click()
            page.locator("#updates-notes").wait_for()
            check("Explicit update check shows version and literal notes",
                  update_calls[-1] == ("check", "POST", {}) and
                  page.locator("#updates-latest").inner_text().endswith("v3.0.10") and
                  page.locator("#updates-notes").text_content() == release_notes and
                  page.locator("#updates-notes em").count() == 0)
            section_box = page.locator("#section-body").bounding_box()
            fitting = []
            for item in page.locator("#section-body .card, #section-body button, #updates-versions").all():
                if item.is_visible():
                    box = item.bounding_box()
                    fitting.append(box["x"] >= section_box["x"] and
                                   box["x"] + box["width"] <= section_box["x"] + section_box["width"] + 1)
            check("Updates fits a narrow layout with long release notes",
                  bool(fitting) and all(fitting) and
                  page.locator("#updates-notes").evaluate("(el) => el.scrollWidth <= el.clientWidth"))
            page.get_by_role("button", name="Update", exact=True).click()
            page.get_by_text("SHA-256 verification failed.", exact=False).wait_for()
            check("Update failure retains the installed version",
                  update_calls[-1] == ("apply", "POST", {"tag": "v3.0.10"})
                  and page.locator("#updates-installed").inner_text().endswith("v3.0.1"))
            page.screenshot(path=args.out / "updates-fixture.png")
            page.locator("#updates-versions").select_option("runtime.old")
            page.get_by_role("button", name="Roll back").click()
            page.get_by_text("Version 0.1.0-22 is ready.", exact=False).wait_for()
            check("Rollback sends only the selected runtime and shows restart instructions",
                  update_calls[-1] == ("rollback", "POST", {"runtime": "runtime.old"}) and check_button.is_disabled())
            doctor_calls = []
            long_tasks = ", ".join(f"task-with-a-very-long-name-{index:02d}" for index in range(5))
            doctor_rows = [
                {"check": "system", "id": "disk-ok", "state": "ok", "vars": {"drive": "C:", "free_gb": 97.6, "total_gb": 929.2}, "fix": None},
                {"check": "ollama", "id": "ollama-down", "state": "problem", "vars": {},
                 "fix": {"id": "start-ollama", "kind": "auto", "command": "az-agents stack only-ollama"}},
                {"check": "runner", "id": "runner-duplicate", "state": "problem", "vars": {"runner": "az-runner", "pid": 4242, "keep": 4141},
                 "fix": {"id": "stop-runner:4242", "kind": "confirm", "command": "kill -TERM 4242"}},
                {"check": "runner", "id": "runner-failed", "state": "warning", "vars": {"runner": "az-runner", "count": 5, "tasks": long_tasks},
                 "fix": {"id": "open:runner", "kind": "open", "section": "runner"}},
                {"check": "settings", "id": "settings-permissions", "state": "problem", "vars": {"files": "secrets.env"},
                 "fix": {"id": "chmod-settings", "kind": "auto", "command": "chmod 600 /home/user/.config/az-agents/secrets.env"}},
            ]
            doctor_state = {"fixed": set()}

            def doctor_fixture(route):
                action = route.request.url.rsplit("/", 1)[1]
                body = route.request.post_data_json if route.request.method == "POST" else None
                doctor_calls.append((action, route.request.method, body))
                if action == "check":
                    rows = [row for row in doctor_rows if not row["fix"] or row["fix"]["id"] not in doctor_state["fixed"]]
                    counts = {state: sum(row["state"] == state for row in rows) for state in ("problem", "warning", "info", "ok")}
                    route.fulfill(json={"groups": [], "findings": rows, "counts": counts})
                elif action == "fix":
                    if body["fix"] in doctor_state["fixed"]:
                        route.fulfill(json={"status": "already-ok", "fix": body["fix"]})
                    elif body["fix"].startswith("stop-runner") and not body["confirmed"]:
                        route.fulfill(status=400, json={"error": "confirm"})
                    else:
                        doctor_state["fixed"].add(body["fix"])
                        route.fulfill(json={"status": "fixed", "fix": body["fix"]})
                elif action == "report":
                    route.fulfill(json={"path": "/home/user/.local/state/az-agents/doctor-reports/az-doctor-20261130-120000.zip",
                                        "folder": "/home/user/.local/state/az-agents/doctor-reports", "files": 9, "bytes": 4096})
                else:
                    route.fulfill(json={"opened": True})

            page.route("**/api/doctor/*", doctor_fixture)
            page.locator(".nav-item[data-section='doctor'] .nav-link").click()
            page.locator(".doctor-row[data-id='ollama-down']").wait_for()
            check("Doctor opens with one read-only check", doctor_calls == [("check", "GET", None)])
            check("Doctor summary counts problems and warnings",
                  page.locator("#doctor-summary").inner_text() == "Problems: 3 · Warnings: 1 · OK: 1")
            check("Doctor explains why each problem matters",
                  "Local models, chat and Codex Qwen cannot answer" in
                  page.locator(".doctor-row[data-id='ollama-down'] .doctor-why").inner_text() and
                  page.locator(".doctor-row[data-id='disk-ok'] .doctor-why").count() == 0)
            check("Doctor lists problems before passed checks in a group",
                  page.locator(".doctor-group[data-group='runner'] .doctor-row").first.get_attribute("data-id") == "runner-duplicate")
            section_box = page.locator("#section-body").bounding_box()
            fitting = []
            for item in page.locator("#section-body .card, #section-body .doctor-row, #section-body button").all():
                if item.is_visible():
                    box = item.bounding_box()
                    fitting.append(box["x"] >= section_box["x"] - 0.5 and
                                   box["x"] + box["width"] <= section_box["x"] + section_box["width"] + 1)
            check("Doctor fits a narrow window with long task names", bool(fitting) and all(fitting) and
                  page.locator("#section-body").evaluate("(el) => el.scrollWidth <= el.clientWidth + 1"))
            page.locator(".doctor-group[data-group='runner']").screenshot(path=args.out / "doctor-fixture-narrow-runner.png")
            page.locator(".doctor-row[data-id='ollama-down']").get_by_role("button", name="Fix", exact=True).click()
            page.get_by_text("Fixed. Checks were run again.").wait_for()
            check("Safe fix runs at once without confirmation",
                  ("fix", "POST", {"fix": "start-ollama", "confirmed": False}) in doctor_calls and
                  page.locator(".doctor-row[data-id='ollama-down']").count() == 0 and doctor_calls[-1][0] == "check")
            page.locator(".doctor-row[data-id='runner-duplicate']").get_by_role("button", name="Fix…").click()
            doctor_dialog = page.get_by_role("dialog", name="Confirm the fix")
            doctor_dialog.wait_for()
            check("Risky fix shows the exact command before it runs",
                  doctor_dialog.locator("#doctor-command").inner_text() == "kill -TERM 4242" and
                  not any(call[0] == "fix" and call[2]["fix"].startswith("stop-runner") for call in doctor_calls))
            box = doctor_dialog.bounding_box()
            check("Doctor confirmation fits the narrow window", box is not None and box["x"] >= 0 and box["x"] + box["width"] <= 480)
            doctor_dialog.get_by_role("button", name="Cancel").click()
            check("Cancelling a risky fix runs nothing",
                  not doctor_dialog.is_visible() and not any(call[0] == "fix" and call[2]["fix"].startswith("stop-runner") for call in doctor_calls))
            page.locator(".doctor-row[data-id='runner-duplicate']").get_by_role("button", name="Fix…").click()
            doctor_dialog.get_by_role("button", name="Run fix").click()
            page.get_by_text("Fixed. Checks were run again.").wait_for()
            check("Confirmed risky fix sends confirmed=true",
                  ("fix", "POST", {"fix": "stop-runner:4242", "confirmed": True}) in doctor_calls)
            page.get_by_role("button", name="Save report").click()
            page.get_by_text("Report saved without keys, tokens or email addresses", exact=False).wait_for()
            check("Save report posts an empty request and offers the folder",
                  ("report", "POST", {}) in doctor_calls and page.locator("#doctor-open-reports").is_visible())
            page.locator(".doctor-row[data-id='runner-failed']").get_by_role("button", name="Open Task queues").click()
            page.locator(".nav-item.active[data-section='runner']").wait_for()
            check("Open button navigates to the section that fixes the problem", True)
            page.set_viewport_size({"width": 1280, "height": 800})
            page.locator(".nav-item[data-section='doctor'] .nav-link").click()
            page.locator(".doctor-row[data-id='settings-permissions']").wait_for()
            problems = page.locator("html").evaluate(LAYOUT_JS)
            check("Doctor layout at 1280x800", not problems, "; ".join(problems[:5]))
            page.screenshot(path=args.out / "doctor-fixture-1280x800.png")
            page.locator("#doctor-groups").screenshot(path=args.out / "doctor-fixture-groups-1280.png")
            page.unroute("**/api/doctor/*", doctor_fixture)
            page.locator(".nav-item[data-section='backups'] .nav-link").click()
            page.locator("#backup-save:enabled").wait_for()
            check("Backups default to disabled with secrets excluded",
                  not page.locator("#backup-enabled").is_checked() and not page.locator("#backup-secrets").is_checked()
                  and page.locator("#backup-run").is_disabled())
            page.locator("#backup-secrets").check()
            page.once("dialog", lambda dialog: dialog.dismiss())
            page.locator("#backup-save").click()
            check("Dismissing the secret warning leaves the existing config untouched",
                  not (config / "az-agents/backup.json").exists())
            page.locator("#backup-secrets").uncheck()
            page.locator("#backup-enabled").check()
            user_folder = temp / "fixture-backup-folder"
            user_folder.mkdir()
            (user_folder / "readme.txt").write_text("A fixture for UI recovery.\n")
            (user_folder / ".env").write_text("PLACEHOLDER=demo-value\n")
            page.locator("#backup-settings").uncheck()
            page.locator("#backup-folders").check()
            page.locator("#backup-folders-list").fill(str(user_folder))
            page.locator("#backup-destination").fill(str(temp / "backup-copies"))
            page.locator("#backup-schedule").select_option("weekly")
            check("Weekly backups show day and time", page.locator("#backup-weekday").is_visible()
                  and page.locator("#backup-time").is_visible())
            page.locator("#backup-schedule").select_option("manual")
            page.locator("#backup-save").click()
            page.locator("#backup-run:enabled").wait_for()
            scanner = shutil.which("gitleaks") or os.access(Path.home() / ".local/bin/gitleaks", os.X_OK)
            if scanner:
                page.locator("#backup-run").click()
                copy = page.locator(".backup-copy").first
                copy.wait_for()
                copy.get_by_role("button", name="Verify").click()
                page.get_by_text("SHA-256 and Git bundle checks passed.").wait_for()
                recovered = temp / "backup-recovered"
                copy.get_by_role("textbox", name="New folder for recovery").fill(str(recovered))
                copy.get_by_role("button", name="Restore").click()
                page.get_by_text(f"Recovered into {recovered}.").wait_for()
                check("Backups can be verified and restored without secret files",
                      (recovered / "data/folders/1-fixture-backup-folder/readme.txt").is_file()
                      and not any(path.name == ".env" for path in recovered.rglob("*")))
                copy.get_by_role("button", name="Restore").click()
                page.get_by_text("That folder already exists. Choose a new folder.").wait_for()
                check("Existing restore folder is left intact", (recovered / "SHA256SUMS").is_file())
            else:
                page.locator("#backup-run").click()
                page.get_by_text("Install Gitleaks to create a filtered backup.").wait_for()
                check("Missing scanner is reported without a saved backup", not page.locator(".backup-copy").count())
            if scanner:
                page.locator("#backup-schedule").select_option("daily")
                page.locator("#backup-time").fill("00:00")
                page.locator("#backup-save").click()
                page.locator(".backup-copy").nth(1).wait_for(timeout=50000)
                check("Launcher scheduler publishes a copy and updates the notification",
                      "Backup created and verified." in page.locator("#backup-last").inner_text())
            for width, height in ((1280, 800), (480, 720)):
                page.set_viewport_size({"width": width, "height": height})
                problems = page.locator("html").evaluate(LAYOUT_JS)
                if width == 480:
                    # At narrow widths the shared top bar scrolls vertically by design.
                    problems = [item for item in problems if not item.startswith(("topbar part ", "chip "))]
                    if page.locator("#section-body").evaluate("(node) => node.scrollWidth > node.clientWidth"):
                        problems.append("Backup controls scroll horizontally")
                check(f"Backups layout at {width}x{height}", not problems, "; ".join(problems[:5]))
                page.screenshot(path=args.out / f"backups-fixture-{width}x{height}.png")
            page.set_viewport_size({"width": 1280, "height": 800})
            page.locator(".nav-item[data-section='profiles'] .nav-link").click()
            page.wait_for_selector("#profiles-enabled")
            check("Profiles are off by default", not page.locator("#profiles-enabled").is_checked()
                  and page.locator("#profile-picker").is_hidden())
            page.locator("#profiles-enabled").click()
            page.wait_for_selector("[data-profile='minimal']")
            check("Four built-in profiles are available", page.locator("[data-profile]").count() == 4)
            check("Minimal hides other sections", page.locator(".nav-item[data-section='models']").count() == 0)
            page.select_option("#profile-picker", "cloud")
            page.locator("#profile-chips").get_by_text("Cloud only", exact=True).wait_for()
            check("Top bar switches profile", page.locator(".nav-item[data-section='agents']").count() == 1
                  and page.locator(".nav-item[data-section='services']").count() == 0)
            page.locator("#copy-cloud").click()
            page.locator("#profile-name").fill("Cloud fixture")
            page.get_by_role("button", name="Save profile", exact=True).click()
            card = page.locator("[data-profile]").filter(has_text="Cloud fixture")
            card.wait_for()
            custom_id = card.get_attribute("data-profile")
            page.locator(f"#edit-{custom_id}").click()
            page.locator("#profile-name").fill("Custom fixture")
            page.locator("input[name='sections'][value='doctor']").check()
            page.get_by_role("button", name="Save profile", exact=True).click()
            page.locator("[data-profile]").filter(has_text="Custom fixture").wait_for()
            page.select_option("#profile-picker", custom_id)
            page.locator("#profile-chips").get_by_text("Custom fixture", exact=True).wait_for()
            check("Custom profile shows edited sections", page.locator(".nav-item[data-section='doctor']").count() == 1)
            page.locator("#profile-create").click()
            page.locator("#profile-name").fill("New fixture")
            page.get_by_role("button", name="Save profile", exact=True).click()
            page.locator("[data-profile]").filter(has_text="New fixture").wait_for()
            check("Custom profile created without a preset", page.locator("[data-profile]").count() == 6)
            page.locator(".nav-item[data-section='settings'] .nav-link").click()
            page.select_option("#set-lang", "ru")
            page.locator("html[lang='ru']").wait_for()
            page.locator(".nav-item[data-section='profiles'] .nav-link").click()
            check("Profile picker is localized", page.locator("#profile-picker").get_attribute("aria-label") == "Сменить профиль"
                  and page.locator("#profile-picker option[value=cloud]").inner_text() == "Только облако")
            for width, height in ((1280, 800), (480, 720)):
                page.set_viewport_size({"width": width, "height": height})
                problems = page.locator("html").evaluate(LAYOUT_JS)
                if width == 480:
                    problems = [item for item in problems if not item.startswith(("topbar part ", "chip "))]
                if page.locator("#section-body").evaluate("(node) => node.scrollWidth > node.clientWidth"):
                    problems.append("Profile controls scroll horizontally")
                check(f"Profiles layout at {width}x{height}", not problems, "; ".join(problems[:5]))
                page.screenshot(path=args.out / f"profiles-fixture-{width}x{height}.png")
            page.once("dialog", lambda dialog: dialog.accept())
            page.locator(f"#delete-{custom_id}").click()
            page.locator("#profile-chips").get_by_text("Минимум", exact=True).wait_for()
            check("Deleting active profile selects Minimal", page.locator(f"[data-profile='{custom_id}']").count() == 0)
            page.locator("#profiles-enabled").click()
            page.locator("#profile-picker").wait_for(state="hidden")
            check("Turning profiles off restores normal navigation", page.locator(".nav-item[data-section='models']").count() == 1)
            page.set_viewport_size({"width": 1280, "height": 800})
            page.locator(".nav-item[data-section='settings'] .nav-link").click()
            page.select_option("#set-lang", "en")
            page.locator("html[lang='en']").wait_for()
            fixture_project = temp / "decision-project"
            fixture_project.mkdir()
            subprocess.run(["git", "init", "-q", str(fixture_project)], env=env, check=True)
            runner_home = Path(env["RUNNER_HOME"])
            (runner_home / "state").mkdir(parents=True, exist_ok=True)
            (runner_home / "pending").mkdir(parents=True, exist_ok=True)
            (runner_home / "pending/task-decision.md").write_text(f"REPO={fixture_project}\n\nReview docs\n")
            (runner_home / "state/task-decision.hold").write_text("decision: D-321")
            (fixture_project / "DECISIONS.md").write_text(
                "## D-321 Docs\n- Task: task-decision\n- Question: Which docs?\n"
                "- Option: English\n- Option: Both\n- Recommendation: Both\n")
            page.locator(".nav-item[data-section='schedule'] .nav-link").click()
            page.locator("#schedule-mode").select_option("cron")
            page.locator("#schedule-folder").fill(str(fixture_project))
            page.locator("#schedule-title").fill("Docs every weekday")
            page.locator("#schedule-prompt").fill("Review the quickstart")
            page.locator("#schedule-goal").fill("Record stale links")
            page.locator("#schedule-cron").fill("0 9 * * 1-5")
            page.locator("#schedule-add").click()
            row = page.locator("[data-schedule]").filter(has_text="Docs every weekday")
            row.wait_for()
            check("Schedule saves UTC cron", "0 9 * * 1-5" in row.inner_text())
            page.locator(".nav-item[data-section='decisions'] .nav-link").click()
            decision = page.locator("[data-decision='D-321']")
            decision.wait_for()
            check("Decisions show question and recommendation", "Which docs?" in decision.inner_text()
                  and "Recommendation: Both" in decision.inner_text())
            for width, height in ((1280, 800), (480, 720)):
                page.set_viewport_size({"width": width, "height": height})
                for section, selector in (("schedule", "[data-schedule]"), ("decisions", "[data-decision]")):
                    page.locator(f".nav-item[data-section='{section}'] .nav-link").click()
                    page.locator(selector).first.wait_for()
                    problems = page.evaluate(LAYOUT_JS)
                    if width == 480:
                        # The mobile status bar deliberately scrolls vertically.
                        problems = [item for item in problems if not item.startswith(("topbar part ", "chip "))]
                    if page.locator("#section-body").evaluate("(node) => node.scrollWidth > node.clientWidth"):
                        problems.append("The section scrolls horizontally")
                    check(f"{section} fixture layout at {width}x{height}", not problems, "; ".join(problems[:5]))
                    page.screenshot(path=args.out / f"{section}-fixture-{width}x{height}.png")
            decision.locator("select").select_option("2")
            page.once("dialog", lambda dialog: dialog.accept())
            decision.get_by_role("button", name="Record answer").click()
            decision.wait_for(state="detached")
            check("Decision answer clears hold", not (runner_home / "state/task-decision.hold").exists()
                  and "- Answer: 2" in (fixture_project / "DECISIONS.md").read_text())
            page.locator(".nav-item[data-section='accounts'] .nav-link").click()
            page.locator("#mcp-target").select_option("claude")
            page.locator("#mcp-install").click()
            page.get_by_text("MCP is registered.", exact=False).wait_for()
            check("Accounts installs MCP to fixture config", "az-ai-center" in
                  json.loads((temp / ".claude.json").read_text())["mcpServers"])
            page.set_viewport_size({"width": 1280, "height": 800})
            check("app runs under CSP without errors", not csp_errors, "; ".join(csp_errors[:3]))
            context.close()

            context = browser.new_context(viewport={"width": 1280, "height": 800}, bypass_csp=True)
            page = context.new_page()
            page.goto(f"http://{BROWSER_HOST}:{port}/?token={token}#settings")
            page.wait_for_selector("#set-theme")
            page.select_option("#set-theme", "light")
            page.wait_for_function("document.documentElement.dataset.theme === 'light'")
            check("theme light applied", True)
            page.locator("#set-scale").fill("1.5")
            page.locator("#set-scale").dispatch_event("change")
            page.wait_for_function("getComputedStyle(document.documentElement).fontSize === '22.5px'")
            problems = page.evaluate(LAYOUT_JS)
            check("scale 150% layout at 1280x800", not problems, "; ".join(problems[:5]))
            page.screenshot(path=args.out / "settings-light-scale150-1280x800.png")
            stored = json.loads((config / "az-agents/ui.json").read_text())
            check("settings saved to ui.json", stored["theme"] == "light" and stored["scale"] == 1.5, str(stored))
            page.select_option("#set-theme", "dark")
            page.locator("#set-scale").fill("1")
            page.locator("#set-scale").dispatch_event("change")
            page.wait_for_function("getComputedStyle(document.documentElement).fontSize === '15px'")
            for width, height in ((1024, 700), (800, 600), (480, 800)):
                page.set_viewport_size({"width": width, "height": height})
                page.wait_for_timeout(200)
                for index, section in enumerate(SECTIONS):
                    page.locator(".nav-link").nth(index).click()
                    problems = page.evaluate(LAYOUT_JS)
                    check(f"adaptive {width}x{height} {section}", not problems, "; ".join(problems[:5]))
                page.locator(".nav-link").first.click()
                page.wait_for_timeout(100)
                page.screenshot(path=args.out / f"home-adaptive-{width}x{height}.png")
            page.set_viewport_size({"width": 1280, "height": 800})
            page.route("**/api/settings/skills", lambda route: route.fulfill(json={"skills": ["review"]}))
            page.locator(".nav-item[data-section='settings'] .nav-link").click()
            page.get_by_role("checkbox", name="Images", exact=True).uncheck()
            page.locator(".nav-item[data-section='images']").wait_for(state="detached")
            page.get_by_label("Launcher section windows").uncheck()
            page.locator(".nav-pop").first.wait_for(state="detached")
            page.get_by_label("Pause runner shortcut").uncheck()
            page.locator("#btn-pause").wait_for(state="hidden")
            page.get_by_label("Stop and resume shortcuts").uncheck()
            page.locator("#btn-stop-all").wait_for(state="hidden")
            page.reload()
            page.locator("#set-theme").wait_for()
            check("section and feature choices persist after reload", page.locator(".nav-pop").count() == 0
                  and page.locator(".nav-item[data-section='images']").count() == 0
                  and not page.locator("#btn-pause").is_visible() and not page.locator("#btn-resume-all").is_visible())
            page.get_by_role("checkbox", name="Images", exact=True).check()
            page.locator(".nav-item[data-section='images']").wait_for()
            page.get_by_label("Launcher section windows").check()
            page.locator(".nav-pop").first.wait_for()

            folder = temp / "project"
            folder.mkdir()
            page.locator("#default-folder").fill(str(folder))
            page.locator("#default-order").fill("codex,claude,qwen")
            page.locator(".settings-grid > section").nth(1).get_by_role("button", name="Save").click()
            page.wait_for_function("(folder) => document.getElementById('default-folder').defaultValue === folder", arg=str(folder))
            page.locator(".nav-item[data-section='agents'] .nav-link").click()
            check("default folder is used in Agents", page.locator("#parity-project").input_value() == str(folder))
            registry = page.locator("#agent-registry")
            registry.locator("[data-agent='deepseek']").wait_for()
            check("paid-provider warning is visible", registry.get_by_text(
                "DeepSeek and API agents are paid", exact=False).is_visible(), registry.inner_text()[:500])
            page.locator("[data-agent='codex'] [data-move='down']").click()
            page.wait_for_function("document.querySelector('#agent-registry [data-agent]').dataset.agent === 'claude'")
            deepseek = page.locator("[data-agent='deepseek']")
            deepseek.locator("summary").click()
            deepseek.get_by_label("Model").fill("fixture-model")
            deepseek.get_by_label("Enabled").check()
            deepseek.get_by_role("button", name="Save").click()
            page.get_by_text("Save the API key in Accounts before enabling this agent.", exact=False).wait_for()
            check("Agents reorder and DeepSeek key requirement", deepseek.get_by_label("Enabled").is_checked())

            page.locator(".nav-item[data-section='settings'] .nav-link").click()

            safe = page.get_by_label("Safe mode for local models")
            safe.wait_for()
            check("local safety defaults to off", not safe.is_checked())
            safe.check()
            page.wait_for_function("document.querySelector('#local-safety:checked:not(:disabled)') !== null")
            check("local safety can be saved", safe.is_checked())

            def editor(collection):
                panel = page.locator(f"[data-collection='{collection}']")
                panel.locator("summary").click()
                return panel

            formats = editor("formats")
            formats.get_by_label("Name").fill("Checklist")
            formats.get_by_label("Format instructions").fill("Use checkboxes.")
            formats.get_by_role("button", name="Save", exact=True).click()
            formats.locator("option", has_text="Checklist").wait_for(state="attached")
            roles = editor("roles")
            roles.get_by_label("Name").fill("Reviewer")
            roles.get_by_label("Description").fill("Reviews a proposed change.")
            roles.get_by_label("Rules").fill("Explain each finding.")
            roles.get_by_label("review", exact=True).check()
            roles.get_by_label("Response format").select_option(label="Checklist")
            roles.get_by_role("button", name="Save", exact=True).click()
            roles.locator("option", has_text="Reviewer").wait_for(state="attached")
            templates = editor("templates")
            templates.get_by_label("Name").fill("Review a change")
            templates.get_by_label("Task prompt").fill("Review the current diff.")
            templates.get_by_label("Role", exact=True).select_option(label="Reviewer")
            templates.get_by_label("Response format").select_option(label="Checklist")
            templates.get_by_role("button", name="Save", exact=True).click()
            templates.locator("option", has_text="Review a change").wait_for(state="attached")
            data = json.loads((config / "az-agents/roles.json").read_text())
            saved_format = next(item for item in data["formats"] if item["name"] == "Checklist")
            saved_role = next(item for item in data["roles"] if item["name"] == "Reviewer")
            saved_template = next(item for item in data["templates"] if item["name"] == "Review a change")
            check("format, role skill, and template persisted and linked",
                  saved_role["skills"] == ["review"] and saved_role["format"] == saved_format["id"]
                  and saved_template["role"] == saved_role["id"]
                  and sum(item.get("builtin", False) for item in data["roles"]) == 10)
            page.screenshot(path=args.out / "settings-library-1280x800.png")
            with page.expect_popup() as popup_info:
                page.locator(".nav-item[data-section='runner'] .nav-pop").click()
            popup = popup_info.value
            popup.wait_for_function("document.body.dataset.section === 'runner'")
            popup.wait_for_selector("#services-chips .chip:not(.muted)", timeout=30000)
            check("separate window opens one section",
                  popup.evaluate("document.body.classList.contains('solo') && getComputedStyle(document.getElementById('sidebar')).display === 'none'"))
            popup.set_viewport_size({"width": 1100, "height": 760})
            popup.screenshot(path=args.out / "separate-window-runner.png")
            with page.expect_popup() as popup_info:
                page.locator(".nav-item[data-section='accounts'] .nav-pop").click()
            accounts = popup_info.value
            accounts.wait_for_function("document.body.dataset.section === 'accounts'")
            field = accounts.get_by_label("API key", exact=True)
            field.wait_for()
            check("separate Accounts window shows a masked API key field",
                  field.get_attribute("type") == "password" and
                  accounts.evaluate("document.body.classList.contains('solo')"))
            key = secrets.token_urlsafe(32)
            field.fill(key)
            accounts.get_by_role("button", name="Save key").click()
            accounts.get_by_text("Key saved.", exact=True).wait_for()
            accounts.get_by_text("••••••••", exact=False).wait_for()
            check("Accounts only displays the mask after saving",
                  field.input_value() == "" and key not in accounts.locator("body").inner_text())
            accounts.once("dialog", lambda dialog: dialog.accept())
            accounts.get_by_role("button", name="Remove key").click()
            accounts.get_by_text("No key saved", exact=True).wait_for()
            check("removing the API key restores the empty state",
                  accounts.get_by_role("button", name="Remove key").is_disabled())
            # Models uses deterministic fixtures. No Ollama pull, creation or deletion is performed.
            model = {"name": "sample:latest", "size": 2**32, "modified_at": "2026-11-30T09:00:00Z",
                     "qwen": False, "litellm": True, "open_webui": "configured"}
            model_data = {"available": True, "disk_free": 20 * 2**30,
                          "gpus": [{"free": 4 * 2**30, "total": 8 * 2**30}], "qwen": "qwen3.5:9b",
                          "models": [model], "job": None}
            calls = []

            def models_fixture(route):
                action = route.request.url.rsplit("/", 1)[1]
                if action == "list":
                    data = model_data
                elif action == "job":
                    data = {"job": model_data["job"]}
                else:
                    body = route.request.post_data_json
                    calls.append((action, body))
                    if action == "preview":
                        data = {"name": "hf.co/team/sample:Q4_K_M", "size": 2**30,
                                "disk_free": 20 * 2**30, "fits": True, "exists": False}
                    elif action == "start":
                        data = {"name": "hf.co/team/sample:Q4_K_M", "state": "running",
                                "stage": "download", "percent": 40}
                        model_data["job"] = data
                        actual["model_job"] = data
                    elif action == "default":
                        model["qwen"] = True
                        data = {"ok": True}
                    else:
                        model_data["models"] = []
                        data = {"ok": True}
                route.fulfill(json=data)

            context.route("**/api/models/*", models_fixture)
            context.route("**/api/status", lambda route: route.fulfill(json=actual))
            with page.expect_popup() as popup_info:
                page.locator(".nav-item[data-section='models'] .nav-pop").click()
            models = popup_info.value
            models.get_by_text("sample:latest", exact=True).wait_for()
            check("separate Models window lists Ollama resources and app associations",
                  models.evaluate("document.body.classList.contains('solo')") and
                  models.get_by_text("Ollama disk: 20 GiB free", exact=False).is_visible() and
                  models.get_by_text("4 GiB of 8 GiB VRAM free", exact=False).is_visible() and
                  models.get_by_text("LiteLLM · Open WebUI configured", exact=False).is_visible())
            models.get_by_label("Model source").select_option("hf")
            models.get_by_label("Hugging Face link").fill("https://huggingface.co/team/sample:Q4_K_M")
            models.get_by_role("button", name="Check size").click()
            models.get_by_text("estimated size 1 GiB · 20 GiB free", exact=False).wait_for()
            models.get_by_role("button", name="Start installation").click()
            bar = models.get_by_role("progressbar", name="Model operation progress")
            bar.wait_for()
            check("Models confirms estimate before starting and renders progress",
                  calls[0][0] == "preview" and calls[1][0] == "start" and calls[1][1]["size"] == 2**30
                  and bar.get_attribute("value") == "40")
            page.get_by_text("Installing model", exact=True).wait_for(timeout=15000)
            check("model progress is visible from other launcher sections",
                  page.locator("#services-chips").get_by_text("Installing model", exact=True).is_visible())
            model_data["job"] = {**model_data["job"], "state": "done"}
            actual["model_job"] = model_data["job"]
            models.get_by_text("Model installed", exact=False).wait_for()
            models.get_by_role("button", name="Use sample:latest for Qwen AUTO").click()
            models.locator("#models-list li").get_by_text("Qwen AUTO default", exact=False).wait_for()
            models.once("dialog", lambda dialog: dialog.dismiss())
            models.get_by_role("button", name="Remove sample:latest").click()
            check("cancelling removal leaves the model installed",
                  models.get_by_text("sample:latest", exact=True).is_visible()
                  and not any(action == "remove" for action, _ in calls))
            models.once("dialog", lambda dialog: dialog.accept())
            models.get_by_role("button", name="Remove sample:latest").click()
            models.get_by_text("No local models are installed.").wait_for()
            check("Models sends the selected default and confirmed removal",
                  calls[-2:] == [("default", {"name": "sample:latest"}),
                                 ("remove", {"name": "sample:latest", "confirm": True})])
            context.close()

            anonymous = browser.new_context().new_page()
            reply = anonymous.goto(f"http://127.0.0.1:{port}/")
            check("no token -> 401", reply.status == 401, str(reply.status))
            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        shutil.rmtree(temp, ignore_errors=True)

    (args.out / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2))
    passed = sum(item["ok"] for item in results)
    print(f"smoke checks: {passed}/{len(results)} passed")
    for failure in failures:
        print("FAIL", failure)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

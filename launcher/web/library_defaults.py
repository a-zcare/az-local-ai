"""Built-in task library with stable identifiers and Russian translations."""

FORMATS = (
    ("brief", ("Brief", "Кратко"), ("Give the outcome and essential checks in a few lines.", "Кратко изложи результат и основные проверки.")),
    ("detailed", ("Detailed", "Подробно"), ("Explain changes, decisions, checks and remaining work.", "Опиши изменения, решения, проверки и оставшуюся работу.")),
    ("report", ("Section 7 report", "Отчёт по разделу 7"), ("Cover work, repositories and files, actual checks, findings, remaining work, decisions, risks and owner input under MASTER §7.", "По §7 MASTER перечисли работу, репозитории и файлы, выполненные проверки, находки, остаток, решения, риски и вопросы владельцу.")),
    ("code", ("Code only", "Только код"), ("Return only the requested code.", "Верни только запрошенный код.")),
    ("plan", ("Plan", "План"), ("List steps in dependency order with acceptance criteria.", "Перечисли шаги с учётом зависимостей и критериями приёмки.")),
    ("table", ("Summary table", "Таблица итогов"), ("Use a table of items, outcomes and verification evidence.", "Приведи таблицу пунктов, результатов и доказательств проверки.")),
)

ROLES = (
    ("architect", ("Architect", "Архитектор"), "analysis", "architecture research", "plan",
     ("Design system boundaries and contracts.", "Проектирует границы системы и контракты."),
     ("Compare feasible designs and record the rationale and migration risks.", "Сравни реализуемые варианты, обоснуй решение и укажи риски миграции.")),
    ("requirements", ("Requirements Analyst", "Аналитик требований"), "analysis", "discovery plan",
     "plan", ("Turn requests into actionable requirements.", "Преобразует запросы в проверяемые требования."),
     ("Trace criteria to evidence and record open questions.", "Свяжи критерии с исходными данными и зафиксируй открытые вопросы.")),
    ("developer", ("Developer", "Разработчик"), "coding", "delivery testing", "detailed",
     ("Implement and verify changes.", "Реализует и проверяет изменения."),
     ("Preserve existing behavior and run the relevant checks.", "Сохрани существующее поведение и запусти подходящие проверки.")),
    ("tester", ("Tester", "Тестировщик"), "tests", "testing browser-qa", "table",
     ("Verify flows and regressions.", "Проверяет сценарии и регрессии."),
     ("Record the environment and separate passes, failures and skipped checks.", "Укажи окружение и отметь пройденные, проваленные и пропущенные проверки.")),
    ("reviewer", ("Code Reviewer", "Ревьюер кода"), "audit", "review testing", "table",
     ("Review changes and compatibility.", "Проверяет изменения и совместимость."),
     ("Prioritize verified findings and cite code locations.", "Упорядочь подтверждённые находки по важности и укажи места в коде.")),
    ("security", ("Security", "Безопасность"), "audit", "review audit", "report",
     ("Review access, data handling and defensive controls.", "Проверяет доступ, обработку данных и защитные меры."),
     ("Use defensive review, mask sensitive values and propose fixes.", "Выполняй защитное ревью, маскируй чувствительные значения и предложи исправления.")),
    ("docs", ("Documentation", "Документация"), "report", "docs release", "detailed",
     ("Write and maintain user and engineering guidance.", "Пишет и поддерживает пользовательскую и техническую документацию."),
     ("Verify commands and describe requirements and recovery.", "Сверь команды и опиши требования и восстановление.")),
    ("ui", ("UI Design", "Дизайн UI"), "coding", "ui accessibility", "plan",
     ("Design workflows and interface states.", "Проектирует сценарии и состояния интерфейса."),
     ("Cover keyboard, responsive layout, loading, empty and error states.", "Проверь клавиатуру, адаптивность, загрузку, пустые состояния и ошибки.")),
    ("images", ("Images", "Изображения"), "images", "ui", "brief",
     ("Create and prepare image assets.", "Создаёт и готовит изображения."),
     ("Follow the brief, verify dimensions and document asset rights.", "Следуй заданию, проверь размеры и зафиксируй права на материалы.")),
    ("audit", ("Audit and Reconciliation", "Аудит и сверка"), "audit", "audit review", "report",
     ("Reconcile inventories, results and evidence.", "Сверяет реестры, результаты и доказательства."),
     ("Record confirmed discrepancies with sources and next actions.", "Зафиксируй подтверждённые расхождения, источники и следующие действия.")),
)

TEMPLATES = (
    ("bugfix", ("Fix a bug", "Исправить ошибку"), "developer", "detailed",
     ("Reproduce and fix a reported issue.", "Воспроизвести и исправить ошибку."),
     ("Describe the expected and actual behavior, find the cause, and apply a focused fix.", "Опиши ожидаемое и фактическое поведение, найди причину и внеси точечное исправление."),
     ("Verify the original steps and related behavior.", "Проверь исходные шаги и связанное поведение.")),
    ("feature", ("New feature", "Новая функция"), "developer", "detailed",
     ("Deliver a requested capability.", "Реализовать запрошенную возможность."),
     ("Define acceptance criteria and implement the requested feature.", "Определи критерии приёмки и реализуй запрошенную функцию."),
     ("Verify the main flow, failures and compatibility.", "Проверь основной сценарий, ошибки и совместимость.")),
    ("review", ("Review", "Ревью"), "reviewer", "table",
     ("Review a proposed change.", "Проверить предложенное изменение."),
     ("Review the current changes and identify verified defects and regressions.", "Проверь текущие изменения и найди подтверждённые дефекты и регрессии."),
     ("Provide prioritized findings with evidence.", "Приведи приоритетные замечания с доказательствами.")),
    ("dependencies", ("Update dependencies", "Обновить зависимости"), "developer", "table",
     ("Update selected dependencies.", "Обновить выбранные зависимости."),
     ("Check compatibility and licenses, then update the specified dependencies.", "Проверь совместимость и лицензии, затем обнови указанные зависимости."),
     ("Verify installation, build and affected behavior.", "Проверь установку, сборку и затронутое поведение.")),
    ("documentation", ("Documentation", "Документация"), "docs", "detailed",
     ("Update guidance for an existing workflow.", "Обновить описание существующего процесса."),
     ("Update the documentation and verify the steps against the current implementation.", "Обнови документацию и сверь шаги с текущей реализацией."),
     ("Readers can follow the documented steps.", "Читатель может выполнить описанные шаги.")),
)


def entry(ident, **fields):
    return {"id": f"standard-{ident}", "builtin": True,
            **{key: values[0] for key, values in fields.items()},
            "ru": {key: values[1] for key, values in fields.items()}}


def defaults():
    roles = [entry(ident, name=name, description=description, rules=rules) | {
        "executor_role": executor, "skills": [f"az-{name}" for name in skills.split()], "format": f"standard-{format_id}"}
        for ident, name, executor, skills, format_id, description, rules in ROLES]
    executor_roles = {role["id"]: role["executor_role"] for role in roles}
    templates = []
    for ident, name, role, format_id, description, prompt, goal in TEMPLATES:
        item = entry(ident, name=name, description=description, prompt=prompt)
        item["role"] = f"standard-{role}"
        item["format"] = f"standard-{format_id}"
        item["runner"] = {"goal": goal[0], "executor_role": executor_roles[item["role"]]}
        item["ru"]["runner"] = {"goal": goal[1]}
        templates.append(item)
    return {"roles": roles, "templates": templates,
            "formats": [entry(ident, name=name, instructions=instructions)
                        for ident, name, instructions in FORMATS]}

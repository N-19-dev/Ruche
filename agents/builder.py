"""
Agent Builder — Exécute les tâches via Claude (complexe) ou Groq (simple).
Route selon le champ 'complexity' de la tâche.
"""

import json
import logging
from pathlib import Path

from database import db
import llm_router
from tools import file_tools, git_tools, shell_tools, review_tools
from bot import notifier

logger = logging.getLogger(__name__)


# --- Outils exposés à Claude via tool-use ---

BUILDER_TOOLS = [
    {
        "name": "read_file",
        "description": "Lit le contenu d'un fichier du projet.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Chemin relatif au repo"}
            },
            "required": ["path"],
        },
    },
    {
        "name": "write_file",
        "description": "Écrit ou écrase un fichier du projet.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Chemin relatif au repo"},
                "content": {"type": "string", "description": "Contenu complet du fichier"},
            },
            "required": ["path", "content"],
        },
    },
    {
        "name": "list_files",
        "description": "Liste les fichiers d'un répertoire du projet.",
        "input_schema": {
            "type": "object",
            "properties": {
                "directory": {"type": "string", "description": "Répertoire relatif au repo (défaut: .)"}
            },
            "required": [],
        },
    },
    {
        "name": "run_command",
        "description": "Lance une commande shell (pytest, npm test, ruff, black…).",
        "input_schema": {
            "type": "object",
            "properties": {
                "cmd": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Commande et arguments, ex: ['pytest', '-q']",
                }
            },
            "required": ["cmd"],
        },
    },
    {
        "name": "git_status",
        "description": "Affiche les fichiers modifiés (git status --short).",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "git_commit",
        "description": "Stage les fichiers donnés et crée un commit.",
        "input_schema": {
            "type": "object",
            "properties": {
                "message": {"type": "string", "description": "Message de commit"},
                "files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Fichiers à stager. Utilise ['.'] pour tout stager.",
                },
            },
            "required": ["message", "files"],
        },
    },
    {
        "name": "ui_search",
        "description": (
            "Recherche dans la base de données UI/UX Pro Max (67 styles, 96 palettes, 57 font pairings, "
            "99 guidelines UX, 25 types de charts). À utiliser AVANT de coder une interface pour obtenir "
            "des recommandations de design précises (couleurs, typographie, animations, CSS)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Ce que tu cherches, ex: 'SaaS dashboard', 'dark mode palette', 'glassmorphism'"},
                "domain": {
                    "type": "string",
                    "enum": ["style", "color", "typography", "chart", "landing", "product", "ux"],
                    "description": "style=UI styles | color=palettes | typography=fonts | chart=graphiques | landing=pages | product=type de produit | ux=guidelines",
                },
                "stack": {
                    "type": "string",
                    "description": "Stack cible : html-tailwind, react, nextjs, astro, vue, svelte, shadcn (optionnel)",
                },
            },
            "required": ["query"],
        },
    },
]


_UI_SEARCH_SCRIPT = Path.home() / ".claude" / "skills" / "ui-ux-pro-max" / "scripts" / "search.py"


def _ui_search(query: str, domain: str | None = None, stack: str | None = None) -> str:
    """Appelle le script UI/UX Pro Max en subprocess."""
    if not _UI_SEARCH_SCRIPT.exists():
        return "UI/UX Pro Max non installé."
    cmd = ["python3", str(_UI_SEARCH_SCRIPT), query, "-n", "3"]
    if domain:
        cmd += ["--domain", domain]
    if stack:
        cmd += ["--stack", stack]
    try:
        result = shell_tools.run_command(cmd, cwd=str(_UI_SEARCH_SCRIPT.parent))
        return result or "Aucun résultat."
    except Exception as e:
        return f"Erreur ui_search : {e}"


async def _dispatch_tool(tool_name: str, tool_input: dict, repo_path: str) -> str:
    try:
        if tool_name == "read_file":
            return file_tools.read_file(tool_input["path"], repo_path)

        elif tool_name == "write_file":
            return file_tools.write_file(tool_input["path"], tool_input["content"], repo_path)

        elif tool_name == "list_files":
            return file_tools.list_files(tool_input.get("directory", "."), repo_path)

        elif tool_name == "run_command":
            return shell_tools.run_command(tool_input["cmd"], cwd=repo_path or ".")

        elif tool_name == "git_status":
            return git_tools.git_status(repo_path or ".")

        elif tool_name == "git_commit":
            files = tool_input.get("files", ["."])
            add_result = git_tools.git_add(files, repo_path or ".")
            commit_result = git_tools.git_commit(tool_input["message"], repo_path or ".")
            return f"{add_result}\n{commit_result}"

        elif tool_name == "ui_search":
            return _ui_search(tool_input["query"], tool_input.get("domain"), tool_input.get("stack"))

        return f"Outil inconnu : {tool_name}"

    except Exception as e:
        logger.exception(f"Erreur outil Builder '{tool_name}'")
        return f"Erreur {tool_name} : {e}"


def _load_prompt(project: dict | None) -> str:
    prompt_path = Path(__file__).parent.parent / "prompts" / "builder.md"
    template = prompt_path.read_text(encoding="utf-8")
    if project:
        ctx = (
            f"Projet : {project['name']}\n"
            f"Description : {project['description'] or 'N/A'}\n"
            f"Repo : {project['repo_path'] or 'N/A'}"
        )
    else:
        ctx = "Aucun projet actif."
    return template.replace("{project_context}", ctx)


async def _run_claude(task: dict, project: dict | None) -> str:
    """Exécute une tâche complexe avec Claude + boucle tool-use."""
    repo_path = (project or {}).get("repo_path", ".")
    system = _load_prompt(project)

    user_msg = (
        f"Tâche : {task['title']}\n\n"
        f"Description : {task['description']}\n\n"
        "Implémente cette tâche en suivant cette méthodologie :\n\n"
        "**Phase 1 — Exploration**\n"
        "- Lis les fichiers existants avant de modifier quoi que ce soit\n"
        "- Comprends le contexte et les patterns déjà en place\n\n"
        "**Phase 2 — TDD (Test-Driven)**\n"
        "- Si la tâche implique une fonction ou une logique → écris d'abord le test\n"
        "- Lance le test pour confirmer qu'il échoue (red)\n"
        "- Implémente le code minimal pour le faire passer (green)\n\n"
        "**Phase 3 — Vérification**\n"
        "- Lance tous les tests disponibles (pytest, npm test…)\n"
        "- Si un test échoue : debug méthodiquement (lis l'erreur, corrige, relance)\n"
        "- Ne commite PAS si des tests échouent\n\n"
        "**Phase 4 — Commit**\n"
        "- Un seul commit avec un message conventionnel (feat:, fix:, refactor:…)\n"
        "- Inclus tous les fichiers modifiés"
    )

    history = [{"role": "user", "content": user_msg}]

    for iteration in range(15):
        response = await llm_router.call_claude(
            messages=history,
            system=system,
            tools=BUILDER_TOOLS,
            max_tokens=4096,
            agent="builder",
            project=(project or {}).get("name"),
            request_summary=task["title"][:50],
        )

        history.append({"role": "assistant", "content": response.content})

        if response.stop_reason == "end_turn":
            return next(
                (block.text for block in response.content if hasattr(block, "text")),
                "Tâche terminée sans message."
            )

        if response.stop_reason == "tool_use":
            tool_results = []
            for block in response.content:
                if block.type == "tool_use":
                    result = await _dispatch_tool(block.name, block.input, repo_path)
                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": result,
                    })
            history.append({"role": "user", "content": tool_results})
            continue

        break

    return "⚠️ Limite d'itérations atteinte (15)."


async def _run_groq(task: dict, project: dict | None) -> str:
    """
    Exécute une tâche simple avec Groq.
    Groq génère un JSON {files, commit_message}, on applique directement.
    """
    repo_path = (project or {}).get("repo_path", ".")
    system = _load_prompt(project)

    user_msg = (
        f"Tâche : {task['title']}\n"
        f"Description : {task['description']}\n\n"
        "Génère le code nécessaire. Réponds UNIQUEMENT en JSON :\n"
        '{"files": [{"path": "chemin/relatif.py", "content": "contenu complet du fichier"}], '
        '"commit_message": "feat: description courte"}\n\n'
        "Pas de markdown, pas d'explication, JUSTE le JSON."
    )

    raw = await llm_router.call_groq(
        messages=[{"role": "user", "content": user_msg}],
        task_type="builder_lint",
        system=system,
        max_tokens=2048,
        agent="builder",
        project=(project or {}).get("name"),
        request_summary=task["title"][:50],
    )

    # Parse JSON
    try:
        cleaned = raw.strip()
        if "```" in cleaned:
            parts = cleaned.split("```")
            for part in parts:
                part = part.strip()
                if part.startswith("json"):
                    part = part[4:].strip()
                try:
                    data = json.loads(part)
                    break
                except json.JSONDecodeError:
                    continue
            else:
                data = {}
        else:
            data = json.loads(cleaned)
    except Exception:
        logger.warning(f"Builder Groq : JSON invalide\n{raw[:300]}")
        return f"⚠️ Groq n'a pas retourné un JSON valide :\n{raw[:500]}"

    results = []
    written_paths = []

    for f in data.get("files", []):
        r = file_tools.write_file(f["path"], f["content"], repo_path)
        results.append(r)
        written_paths.append(f["path"])

    if written_paths and repo_path and Path(repo_path).exists():
        git_tools.git_add(written_paths, repo_path)
        commit_msg = data.get("commit_message", f"feat: {task['title'][:60]}")
        commit_result = git_tools.git_commit(commit_msg, repo_path)
        results.append(commit_result)

    return "\n".join(results) or "Aucun fichier généré."


async def run_builder(task_id: int, project: dict | None = None) -> str:
    """
    Exécute une tâche par son ID.
    - complexity='simple' → Groq kimi-k2
    - complexity='complex' → Claude Sonnet avec tool-use
    """
    agent = await db.get_agent("builder")
    if not agent or not agent["active"]:
        return "⚠️ Agent Builder inactif."

    task = await db.get_task(task_id)
    if not task:
        return f"❌ Tâche #{task_id} introuvable."

    if task["status"] == "in_progress":
        return f"⚠️ Tâche #{task_id} déjà en cours d'exécution."

    await db.update_task(task_id, status="in_progress")
    await db.log_action("builder", "start_task", f"Début #{task_id} : {task['title']}")

    try:
        complexity = task.get("complexity", "complex")

        # Si budget > 95%, tout passe sur Groq automatiquement
        from costs.alerts import builder_force_groq
        if builder_force_groq and complexity == "complex":
            complexity = "simple"
            logger.warning(f"Builder : budget > 95%, tâche #{task_id} forcée sur Groq")

        logger.info(f"Builder : tâche #{task_id} ({complexity}) → {'Claude' if complexity == 'complex' else 'Groq'}")

        if complexity == "simple":
            result = await _run_groq(task, project)
        else:
            result = await _run_claude(task, project)

        await db.update_task(task_id, status="done", result=result[:1000])
        await db.log_action("builder", "complete_task", f"✅ #{task_id} terminée : {task['title']}")

        # Post-commit : code review (Groq, gratuit) + security review (Claude)
        if repo_path and Path(repo_path).exists():
            diff = git_tools.git_diff_last_commit(repo_path)

            # Code review via Groq (toujours, gratuit)
            code_issues = await review_tools.run_code_review(diff, task["title"], project_name)
            if code_issues:
                await notifier.notify(
                    f"👀 *Code Review — #{task_id}*\n`{task['title'][:60]}`\n\n{code_issues}"
                )
                await db.log_action("builder", "code_review_finding", f"#{task_id}: {code_issues[:200]}")

            # Security review via Claude (seulement pour les tâches complexes)
            if complexity == "complex":
                sec_issues = await review_tools.run_security_review(diff, project_name)
                if sec_issues:
                    await notifier.notify(
                        f"🔒 *Security Review — #{task_id}*\n`{task['title'][:60]}`\n\n{sec_issues}"
                    )
                    await db.log_action("builder", "security_finding", f"#{task_id}: {sec_issues[:200]}")

        return result

    except Exception as e:
        logger.exception(f"Builder : erreur tâche #{task_id}")
        await db.update_task(task_id, status="failed", result=str(e)[:500])
        await db.log_action("builder", "fail_task", f"❌ #{task_id} échouée : {e}")
        return f"❌ Erreur : {e}"

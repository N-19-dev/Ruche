"""
Agent Watcher — Surveillance en arrière-plan (cron horaire).

Checks (sans LLM) :
  - git status : modifications non commitées
  - ruff : erreurs lint Python
  - npm audit : vulnérabilités Node.js

Si problèmes détectés → résumé via Groq llama-3.1-8b → alerte Telegram.
Si tout va bien → silence total.
"""

import logging
from pathlib import Path

from database import db
import llm_router
from tools import git_tools, shell_tools, review_tools
from bot import notifier

logger = logging.getLogger(__name__)

_SYSTEM = (
    "Tu es l'Agent Watcher de Ruche. "
    "Résume les problèmes détectés de façon concise pour un développeur. "
    "Maximum 3 phrases. Indique ce qui est critique vs mineur."
)


async def _check_git(repo: str) -> str | None:
    status = git_tools.git_status(repo)
    if status and status != "Aucune modification.":
        return f"Modifications non commitées :\n{status}"
    return None


async def _check_lint(repo: str) -> str | None:
    py_files = list(Path(repo).rglob("*.py"))
    # Exclure le venv
    py_files = [f for f in py_files if ".venv" not in str(f) and "__pycache__" not in str(f)]
    if not py_files:
        return None

    out = shell_tools.run_command(["ruff", "check", "."], cwd=repo)
    if not out or out == "(pas de sortie)":
        return None
    # ruff retourne exit 0 si pas d'erreur, mais le texte peut contenir "All checks passed"
    if "all checks passed" in out.lower() or "no issues found" in out.lower():
        return None
    # Filtre : on ne remonte que s'il y a des erreurs (pas juste des warnings mineurs)
    if "error" in out.lower() or out.strip().startswith("Found"):
        return f"Lint (ruff) :\n{out[:600]}"
    return None


async def _check_npm_audit(repo: str) -> str | None:
    if not (Path(repo) / "package.json").exists():
        return None
    out = shell_tools.run_command(["npm", "audit", "--audit-level=high"], cwd=repo)
    if not out:
        return None
    lower = out.lower()
    if "0 vulnerabilities" in lower or "found 0" in lower:
        return None
    if "high" in lower or "critical" in lower:
        return f"npm audit :\n{out[:600]}"
    return None


async def _check_health(repo: str, project_name: str) -> str | None:
    """Dashboard qualité : ruff, mypy, pytest. Sans LLM."""
    health = review_tools.run_health_check(repo)
    if not health["issues"]:
        return None
    score = health["score"]
    issues_str = " | ".join(health["issues"])
    return f"Health score : {score}/10\n{issues_str}"


async def _should_run_weekly_audit(project_name: str) -> bool:
    """Vérifie si l'audit hebdomadaire doit tourner (pas fait depuis 7 jours)."""
    recent = await db.get_recent_actions(hours=168)  # 7 jours
    for action in recent:
        if action["agent_name"] == "watcher" and action["action_type"] == "security_audit":
            return False
    return True


async def run_watcher(project: dict | None = None) -> str | None:
    """
    Lance tous les checks sur le projet actif.
    Retourne le message d'alerte si problèmes, None si tout va bien.
    """
    agent = await db.get_agent("watcher")
    if not agent or not agent["active"]:
        logger.debug("Watcher inactif.")
        return None

    if not project:
        project = await db.get_active_project()

    if not project:
        logger.debug("Watcher : aucun projet actif.")
        return None

    repo = project.get("repo_path", "")
    if not repo or not Path(repo).exists():
        logger.debug(f"Watcher : repo introuvable ({repo})")
        return None

    logger.info(f"Watcher : check du projet '{project['name']}' ({repo})")

    issues: list[str] = []

    git_issue = await _check_git(repo)
    if git_issue:
        issues.append(git_issue)

    lint_issue = await _check_lint(repo)
    if lint_issue:
        issues.append(lint_issue)

    npm_issue = await _check_npm_audit(repo)
    if npm_issue:
        issues.append(npm_issue)

    # Health check (ruff + mypy + pytest, sans LLM)
    health_issue = await _check_health(repo, project["name"])
    if health_issue:
        issues.append(health_issue)

    if not issues:
        await db.log_action("watcher", "check_ok", f"RAS — {project['name']}")
        logger.info(f"Watcher : aucun problème détecté sur '{project['name']}'")
    else:
        # Résumé via Groq
        problems_text = "\n\n".join(f"=== {i + 1} ===\n{issue}" for i, issue in enumerate(issues))
        summary = await llm_router.call_groq(
            messages=[{
                "role": "user",
                "content": f"Résume ces problèmes pour un dev (3 phrases max) :\n\n{problems_text}"
            }],
            task_type="watcher_summary",
            system=_SYSTEM,
            max_tokens=256,
            agent="watcher",
            project=project["name"],
            request_summary="watcher check",
        )
        alert = (
            f"⚠️ *Watcher — {project['name']}*\n"
            f"{len(issues)} problème(s) détecté(s)\n\n"
            f"{summary}"
        )
        await db.log_action(
            "watcher", "alert",
            f"{len(issues)} problème(s) : {', '.join(i.split(':')[0] for i in issues)}"
        )
        return alert

    # Audit sécurité hebdomadaire (Claude, 1x/semaine)
    if await _should_run_weekly_audit(project["name"]):
        logger.info(f"Watcher : lancement audit sécurité hebdomadaire — '{project['name']}'")
        await db.log_action("watcher", "security_audit", f"Audit hebdomadaire — {project['name']}")
        audit_report = await review_tools.run_weekly_security_audit(repo, project["name"])
        if audit_report:
            # Écrit le rapport dans Notion
            try:
                from tools.notion_tools import notion_append_audit
                await notion_append_audit(project["name"], audit_report)
            except Exception:
                pass
            return (
                f"🔒 *Audit sécurité hebdomadaire — {project['name']}*\n\n"
                f"{audit_report[:3000]}"
            )

    return None


async def run_watcher_and_notify(project: dict | None = None):
    """
    Version utilisée par le cron : run + envoie l'alerte si besoin.
    """
    try:
        alert = await run_watcher(project)
        if alert:
            await notifier.notify(alert)
    except Exception:
        logger.exception("Erreur Watcher")

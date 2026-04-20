"""
Agent Planner — Découpe les demandes en tâches via Groq llama-3.3-70b.
Sauvegarde les tâches en DB et retourne la liste créée.
"""

import json
import logging
from pathlib import Path

from database import db
import llm_router

logger = logging.getLogger(__name__)


def _load_prompt(project: dict | None) -> str:
    prompt_path = Path(__file__).parent.parent / "prompts" / "planner.md"
    template = prompt_path.read_text(encoding="utf-8")
    if project:
        ctx = f"Projet : {project['name']}\nDescription : {project['description'] or 'N/A'}\nRepo : {project['repo_path'] or 'N/A'}"
    else:
        ctx = "Aucun projet actif."
    return template.replace("{project_context}", ctx)


def _parse_tasks(raw: str) -> list[dict]:
    """Extrait le JSON de la réponse Groq (tolère les blocs markdown)."""
    cleaned = raw.strip()
    # Retire les balises markdown code block si présentes
    if "```" in cleaned:
        parts = cleaned.split("```")
        for part in parts:
            part = part.strip()
            if part.startswith("json"):
                part = part[4:].strip()
            try:
                result = json.loads(part)
                if isinstance(result, list):
                    return result
            except json.JSONDecodeError:
                continue
    # Essai direct
    try:
        result = json.loads(cleaned)
        if isinstance(result, list):
            return result
    except json.JSONDecodeError:
        pass
    return []


async def _validate_request(request: str, project: dict | None) -> str:
    """
    Valide et clarifie la demande avant de la découper (Groq, gratuit).
    Retourne la demande reformulée ou la demande originale si claire.
    """
    project_ctx = f"Projet : {project['name']}" if project else "Aucun projet actif."
    raw = await llm_router.call_groq(
        messages=[{"role": "user", "content": (
            f"{project_ctx}\n\n"
            f"Demande reçue : {request}\n\n"
            "Analyse cette demande :\n"
            "1. Est-elle claire et bien définie ? (oui/non)\n"
            "2. Quel est l'objectif réel (pas les moyens, l'objectif) ?\n"
            "3. Y a-t-il une approche plus simple ou plus efficace ?\n\n"
            "Réponds en 2-3 phrases maximum. "
            "Si la demande est claire → commence par 'OK:' suivi de la reformulation. "
            "Si elle est ambiguë → commence par 'AMBIGU:' et pose LA question clé."
        )}],
        task_type="quick_classification",
        system="Tu es un tech lead senior. Analyse les demandes avant implémentation.",
        max_tokens=200,
        agent="planner",
        project=project["name"] if project else None,
        request_summary=f"validate: {request[:40]}",
    )
    return raw.strip()


async def run_planner(request: str, project: dict | None = None) -> list[dict]:
    """
    Découpe une demande en tâches atomiques via Groq.
    Retourne la liste des tâches créées en DB.
    """
    agent = await db.get_agent("planner")
    if not agent or not agent["active"]:
        logger.warning("Agent Planner inactif.")
        return []

    # Validation de la demande avant décomposition
    validation = await _validate_request(request, project)
    logger.info(f"Planner validation : {validation[:100]}")

    # Si ambigu → crée une tâche de clarification au lieu de décomposer dans le vide
    if validation.upper().startswith("AMBIGU"):
        clarif_task = await db.create_task(
            title=f"[Clarification] {request[:60]}",
            description=f"Le Planner a besoin de précisions :\n{validation}",
            priority=1,
            complexity="simple",
            project=project["name"] if project else None,
        )
        await db.log_action("planner", "needs_clarification", f"Demande ambiguë : {request[:80]}")
        logger.info(f"Planner : demande ambiguë, tâche de clarification créée")
        return [clarif_task]

    system = _load_prompt(project)

    user_msg = (
        f"Demande : {request}\n\n"
        "Décompose cette demande en tâches techniques atomiques.\n"
        "Réponds UNIQUEMENT avec un JSON array. Format exact :\n"
        "[\n"
        '  {"title": "Titre court", "description": "Ce que cette tâche fait exactement", '
        '"priority": 1, "complexity": "simple"}\n'
        "]\n\n"
        "Règles :\n"
        "- priority : 1=haute, 2=moyenne, 3=basse\n"
        "- complexity : 'simple' (< 50 lignes, refacto, lint) ou 'complex' (nouvelle feature, algo, archi)\n"
        "- Maximum 5 tâches\n"
        "- Pas de markdown, pas d'explication, JUSTE le JSON array"
    )

    raw = await llm_router.call_groq(
        messages=[{"role": "user", "content": user_msg}],
        task_type="planner",
        system=system,
        max_tokens=1024,
        agent="planner",
        project=project["name"] if project else None,
        request_summary=request[:50],
    )

    tasks_data = _parse_tasks(raw)
    if not tasks_data:
        logger.warning(f"Planner : JSON invalide reçu de Groq.\nRaw : {raw[:300]}")
        # Fallback : une seule tâche avec la demande complète
        tasks_data = [{"title": request[:80], "description": request, "priority": 2, "complexity": "complex"}]

    created = []
    for t in tasks_data:
        task = await db.create_task(
            title=str(t.get("title", "Sans titre"))[:200],
            description=str(t.get("description", "")),
            priority=int(t.get("priority", 2)),
            complexity=str(t.get("complexity", "simple")),
            project=project["name"] if project else None,
        )
        created.append(task)
        await db.log_action("planner", "create_task", f"Tâche créée : {task['title']}")

    logger.info(f"Planner : {len(created)} tâche(s) créée(s) pour '{request[:50]}'")

    # Log les tâches dans Notion
    if created and project:
        try:
            from tools.notion_tools import notion_log_tasks
            await notion_log_tasks(project["name"], created)
        except Exception:
            pass

    return created

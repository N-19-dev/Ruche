"""
Notion tools — Lecture et écriture dans la base de données Projets Notion.
Utilise l'API Notion v1 directement via httpx (compatible avec toutes les versions).

Utilisé par :
  - Admin   : notion_write_note() sur demande ("note : ...")
  - Watcher : notion_append_audit() après l'audit hebdomadaire
  - Planner : notion_log_tasks() après la création de tâches
"""

import logging
import httpx
from datetime import datetime

from config import NOTION_API_KEY, NOTION_PROJECTS_DB_ID

logger = logging.getLogger(__name__)

_NOTION_VERSION = "2022-06-28"
_BASE = "https://api.notion.com/v1"


def _headers() -> dict:
    if not NOTION_API_KEY or NOTION_API_KEY == "your_notion_secret_here":
        raise RuntimeError("NOTION_API_KEY non configurée dans .env")
    return {
        "Authorization": f"Bearer {NOTION_API_KEY}",
        "Notion-Version": _NOTION_VERSION,
        "Content-Type": "application/json",
    }


async def find_project_page_id(project_name: str) -> str | None:
    """Cherche la page du projet dans la base Notion. Retourne le page_id ou None."""
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post(
                f"{_BASE}/databases/{NOTION_PROJECTS_DB_ID}/query",
                headers=_headers(),
                json={},
            )
            r.raise_for_status()
            for page in r.json().get("results", []):
                title_prop = page.get("properties", {}).get("Nom", {})
                titles = title_prop.get("title", [])
                if titles:
                    name = titles[0].get("plain_text", "")
                    if project_name.lower() in name.lower() or name.lower() in project_name.lower():
                        return page["id"]
        return None
    except Exception as e:
        logger.warning(f"notion: find_project_page_id failed: {e}")
        return None


async def create_project_in_notion(
    name: str, stack: str = "", description: str = "", repo: str = ""
) -> str | None:
    """Crée une nouvelle entrée dans la base Projets Notion. Retourne le page_id ou None."""
    try:
        props: dict = {
            "Nom": {"title": [{"text": {"content": name}}]},
            "Statut": {"select": {"name": "Actif"}},
        }
        if stack:
            props["Stack"] = {"rich_text": [{"text": {"content": stack}}]}
        if description:
            props["Description"] = {"rich_text": [{"text": {"content": description[:2000]}}]}
        if repo:
            props["Repo"] = {"url": repo}

        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post(
                f"{_BASE}/pages",
                headers=_headers(),
                json={
                    "parent": {"database_id": NOTION_PROJECTS_DB_ID},
                    "properties": props,
                    "children": [{"object": "block", "type": "heading_2",
                                  "heading_2": {"rich_text": [{"text": {"content": "Notes"}}]}}],
                },
            )
            r.raise_for_status()
            page_id = r.json()["id"]
            logger.info(f"notion: projet '{name}' créé (id={page_id})")
            return page_id
    except Exception as e:
        logger.warning(f"notion: create_project_in_notion failed: {e}")
        return None


async def _append_blocks(page_id: str, blocks: list[dict]) -> bool:
    """Ajoute des blocs à une page Notion."""
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.patch(
                f"{_BASE}/blocks/{page_id}/children",
                headers=_headers(),
                json={"children": blocks},
            )
            r.raise_for_status()
            return True
    except Exception as e:
        logger.warning(f"notion: _append_blocks failed: {e}")
        return False


async def notion_write_note(project_name: str, note: str, section: str = "Note") -> bool:
    """Ajoute une note datée à la page du projet. Crée la page si elle n'existe pas."""
    page_id = await find_project_page_id(project_name)
    if not page_id:
        logger.info(f"notion: page '{project_name}' introuvable, création...")
        page_id = await create_project_in_notion(project_name)
        if not page_id:
            return False

    timestamp = datetime.now().strftime("%d/%m/%Y %H:%M")
    blocks = [
        {"object": "block", "type": "callout", "callout": {
            "rich_text": [{"text": {"content": f"[{timestamp}] {section}"}}],
            "icon": {"type": "emoji", "emoji": "📝"},
            "color": "gray_background",
        }},
        {"object": "block", "type": "paragraph", "paragraph": {
            "rich_text": [{"text": {"content": note[:2000]}}],
        }},
        {"object": "block", "type": "divider", "divider": {}},
    ]
    ok = await _append_blocks(page_id, blocks)
    if ok:
        logger.info(f"notion: note ajoutée à '{project_name}'")
    return ok


async def notion_append_audit(project_name: str, audit_report: str) -> bool:
    """Ajoute le rapport d'audit sécurité hebdomadaire à la page projet."""
    page_id = await find_project_page_id(project_name)
    if not page_id:
        return False

    timestamp = datetime.now().strftime("%d/%m/%Y")
    chunks = [audit_report[i:i+1900] for i in range(0, len(audit_report), 1900)]

    blocks: list[dict] = [{"object": "block", "type": "callout", "callout": {
        "rich_text": [{"text": {"content": f"Audit sécurité — {timestamp}"}}],
        "icon": {"type": "emoji", "emoji": "🔒"},
        "color": "red_background",
    }}]
    for chunk in chunks[:5]:
        blocks.append({"object": "block", "type": "paragraph", "paragraph": {
            "rich_text": [{"text": {"content": chunk}}],
        }})
    blocks.append({"object": "block", "type": "divider", "divider": {}})
    return await _append_blocks(page_id, blocks)


async def notion_log_tasks(project_name: str, tasks: list[dict]) -> bool:
    """Ajoute la liste des tâches créées par le Planner à la page projet."""
    if not tasks:
        return False
    page_id = await find_project_page_id(project_name)
    if not page_id:
        return False

    timestamp = datetime.now().strftime("%d/%m/%Y %H:%M")
    lines = "\n".join(
        f"• [{t.get('complexity', '?')}] {t.get('title', 'Sans titre')}"
        for t in tasks
    )
    blocks = [
        {"object": "block", "type": "callout", "callout": {
            "rich_text": [{"text": {"content": f"Tâches créées — {timestamp}"}}],
            "icon": {"type": "emoji", "emoji": "📋"},
            "color": "blue_background",
        }},
        {"object": "block", "type": "paragraph", "paragraph": {
            "rich_text": [{"text": {"content": lines[:2000]}}],
        }},
        {"object": "block", "type": "divider", "divider": {}},
    ]
    return await _append_blocks(page_id, blocks)

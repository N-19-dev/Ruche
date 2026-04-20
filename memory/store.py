"""
Mémoire sémantique via ChromaDB (local, gratuit).
Stocke les décisions, tâches terminées, et contexte projet.
Permet de retrouver des précédents pertinents avant d'agir.
"""

import logging
from pathlib import Path
from datetime import datetime

import chromadb
from chromadb.config import Settings

from config import DB_PATH

logger = logging.getLogger(__name__)

# Chemin du store ChromaDB (à côté de la DB SQLite)
_CHROMA_PATH = str(Path(DB_PATH).parent / "chroma_store")

_client: chromadb.ClientAPI | None = None
_decisions: chromadb.Collection | None = None
_tasks: chromadb.Collection | None = None


def _get_client() -> chromadb.ClientAPI:
    global _client
    if _client is None:
        _client = chromadb.PersistentClient(
            path=_CHROMA_PATH,
            settings=Settings(anonymized_telemetry=False),
        )
    return _client


def _get_decisions() -> chromadb.Collection:
    global _decisions
    if _decisions is None:
        _decisions = _get_client().get_or_create_collection(
            name="decisions",
            metadata={"hnsw:space": "cosine"},
        )
    return _decisions


def _get_tasks_collection() -> chromadb.Collection:
    global _tasks
    if _tasks is None:
        _tasks = _get_client().get_or_create_collection(
            name="tasks_history",
            metadata={"hnsw:space": "cosine"},
        )
    return _tasks


# --- Décisions ---

def store_decision(
    decision_id: str,
    text: str,
    action_type: str,
    outcome: str,
    project: str | None = None,
):
    """
    Stocke une décision d'approbation pour référence future.
    outcome : 'approved', 'rejected', 'approved_once'
    """
    try:
        col = _get_decisions()
        col.upsert(
            ids=[decision_id],
            documents=[text],
            metadatas=[{
                "action_type": action_type,
                "outcome": outcome,
                "project": project or "",
                "timestamp": datetime.now().isoformat(),
            }],
        )
    except Exception:
        logger.exception(f"store_decision({decision_id})")


def search_similar_decisions(query: str, n: int = 3, min_score: float = 0.75) -> list[dict]:
    """
    Recherche les décisions passées les plus similaires à la requête.
    min_score : seuil de similarité cosinus (0-1). En dessous = résultat ignoré.
    Retourne une liste de {text, action_type, outcome, project, timestamp}.
    """
    try:
        col = _get_decisions()
        if col.count() == 0:
            return []
        results = col.query(
            query_texts=[query],
            n_results=min(n, col.count()),
            include=["documents", "metadatas", "distances"],
        )
        out = []
        for i, doc in enumerate(results["documents"][0]):
            # ChromaDB retourne des distances cosinus : 0 = identique, 2 = opposé
            # On convertit en score de similarité : 1 - distance/2
            distance = results["distances"][0][i]
            score = 1.0 - distance / 2.0
            if score < min_score:
                continue
            meta = results["metadatas"][0][i]
            out.append({"text": doc, "score": round(score, 2), **meta})
        return out
    except Exception:
        logger.exception("search_similar_decisions")
        return []


# --- Tâches ---

def store_task(
    task_id: str,
    title: str,
    description: str,
    result: str,
    project: str | None = None,
):
    """Stocke une tâche terminée pour éviter de refaire le même travail."""
    try:
        col = _get_tasks_collection()
        text = f"{title}\n{description}"
        col.upsert(
            ids=[task_id],
            documents=[text],
            metadatas=[{
                "title": title,
                "result_summary": result[:200],
                "project": project or "",
                "timestamp": datetime.now().isoformat(),
            }],
        )
    except Exception:
        logger.exception(f"store_task({task_id})")


def search_similar_tasks(query: str, n: int = 3, min_score: float = 0.75) -> list[dict]:
    """
    Recherche des tâches similaires déjà réalisées.
    min_score : seuil de similarité cosinus. En dessous = résultat ignoré.
    """
    try:
        col = _get_tasks_collection()
        if col.count() == 0:
            return []
        results = col.query(
            query_texts=[query],
            n_results=min(n, col.count()),
            include=["documents", "metadatas", "distances"],
        )
        out = []
        for i, doc in enumerate(results["documents"][0]):
            distance = results["distances"][0][i]
            score = 1.0 - distance / 2.0
            if score < min_score:
                continue
            meta = results["metadatas"][0][i]
            out.append({"text": doc, "score": round(score, 2), **meta})
        return out
    except Exception:
        logger.exception("search_similar_tasks")
        return []


# --- Context projet ---

def store_project_context(project_name: str, context_text: str):
    """Met à jour le contexte sémantique d'un projet."""
    try:
        col = _get_client().get_or_create_collection("project_contexts")
        col.upsert(
            ids=[project_name],
            documents=[context_text],
            metadatas=[{"timestamp": datetime.now().isoformat()}],
        )
    except Exception:
        logger.exception(f"store_project_context({project_name})")


def get_relevant_context(query: str, n: int = 2) -> list[str]:
    """Retourne les contextes projet les plus pertinents pour une requête."""
    try:
        col = _get_client().get_or_create_collection("project_contexts")
        if col.count() == 0:
            return []
        results = col.query(query_texts=[query], n_results=min(n, col.count()))
        return results["documents"][0]
    except Exception:
        logger.exception("get_relevant_context")
        return []

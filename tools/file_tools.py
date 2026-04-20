"""Lecture/écriture de fichiers dans le repo du projet."""

import logging
from pathlib import Path

logger = logging.getLogger(__name__)


def _resolve(path: str, repo_path: str) -> Path:
    """Résout un chemin relatif au repo. Bloque les traversées (..)."""
    base = Path(repo_path).resolve() if repo_path else Path(".").resolve()
    target = (base / path).resolve()
    if not str(target).startswith(str(base)):
        raise PermissionError(f"Accès refusé : {path} est hors du repo.")
    return target


def read_file(path: str, repo_path: str = "") -> str:
    try:
        full = _resolve(path, repo_path)
        if not full.exists():
            return f"Fichier introuvable : {path}"
        content = full.read_text(encoding="utf-8")
        if len(content) > 8000:
            content = content[:8000] + f"\n... (tronqué, {len(content)} caractères total)"
        return content
    except PermissionError as e:
        return str(e)
    except Exception as e:
        logger.exception(f"read_file {path}")
        return f"Erreur lecture : {e}"


def write_file(path: str, content: str, repo_path: str = "") -> str:
    try:
        full = _resolve(path, repo_path)
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(content, encoding="utf-8")
        return f"✅ Fichier écrit : {path} ({len(content)} caractères)"
    except PermissionError as e:
        return str(e)
    except Exception as e:
        logger.exception(f"write_file {path}")
        return f"Erreur écriture : {e}"


def list_files(directory: str = ".", repo_path: str = "") -> str:
    try:
        base = _resolve(directory, repo_path)
        if not base.exists():
            return f"Répertoire introuvable : {directory}"
        files = []
        for f in sorted(base.rglob("*")):
            if f.is_file() and ".git" not in f.parts and "__pycache__" not in f.parts:
                rel = f.relative_to(base)
                files.append(str(rel))
        if not files:
            return "Répertoire vide."
        return "\n".join(files[:150])
    except PermissionError as e:
        return str(e)
    except Exception as e:
        logger.exception(f"list_files {directory}")
        return f"Erreur liste : {e}"

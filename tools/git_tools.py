"""Opérations git via subprocess."""

import subprocess
import logging
from pathlib import Path

logger = logging.getLogger(__name__)


def _run(cmd: list[str], cwd: str) -> tuple[str, str, int]:
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, cwd=cwd, timeout=30
        )
        return result.stdout.strip(), result.stderr.strip(), result.returncode
    except subprocess.TimeoutExpired:
        return "", "Timeout (30s)", 1
    except Exception as e:
        return "", str(e), 1


def git_status(repo_path: str) -> str:
    if not repo_path or not Path(repo_path).exists():
        return "Repo introuvable."
    out, err, code = _run(["git", "status", "--short"], repo_path)
    if code != 0:
        return f"Erreur git status : {err}"
    return out or "Aucune modification."


def git_diff(repo_path: str, staged: bool = False) -> str:
    args = ["git", "diff"]
    if staged:
        args.append("--cached")
    out, err, code = _run(args, repo_path)
    if code != 0:
        return f"Erreur git diff : {err}"
    return out[:4000] or "Aucun diff."


def git_add(files: list[str], repo_path: str) -> str:
    if not files:
        return "Aucun fichier à stager."
    out, err, code = _run(["git", "add"] + files, repo_path)
    if code != 0:
        return f"Erreur git add : {err}"
    return f"✅ Staged : {', '.join(files)}"


def git_commit(message: str, repo_path: str) -> str:
    out, err, code = _run(["git", "commit", "-m", message], repo_path)
    if code != 0:
        return f"Erreur git commit : {err}"
    return f"✅ Commit : {message}\n{out}"


def git_log(repo_path: str, n: int = 5) -> str:
    out, err, code = _run(
        ["git", "log", f"-{n}", "--oneline"], repo_path
    )
    if code != 0:
        return f"Erreur git log : {err}"
    return out or "Aucun commit."


def git_branch(repo_path: str) -> str:
    if not repo_path or not Path(repo_path).exists():
        return "Repo introuvable."
    out, err, code = _run(["git", "branch", "--show-current"], repo_path)
    if code != 0:
        return f"Erreur git branch : {err}"
    return out or "(branche détachée)"


def git_diff_last_commit(repo_path: str) -> str:
    """Retourne le diff complet du dernier commit (pour review post-commit)."""
    if not repo_path or not Path(repo_path).exists():
        return ""
    out, err, code = _run(["git", "show", "HEAD", "--format=", "--diff-filter=ACM"], repo_path)
    if code != 0:
        return ""
    return out[:8000]

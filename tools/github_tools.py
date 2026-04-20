"""
Intégration GitHub via PyGithub.
Détecte automatiquement le repo GitHub depuis le remote git local.
"""

import logging
import re
import subprocess
from functools import lru_cache

from github import Github, GithubException
from config import GITHUB_TOKEN

logger = logging.getLogger(__name__)

# Taille max du diff envoyé à Claude pour review (tokens ≈ chars/4)
_MAX_DIFF_CHARS = 12_000


@lru_cache(maxsize=1)
def _get_client() -> Github:
    if not GITHUB_TOKEN:
        raise ValueError("GITHUB_TOKEN manquant dans .env")
    return Github(GITHUB_TOKEN)


def _parse_remote_url(url: str) -> tuple[str, str] | None:
    """
    Extrait (owner, repo) depuis une URL remote GitHub.
    Supporte HTTPS et SSH.
    """
    url = url.strip().removesuffix(".git")
    # SSH : git@github.com:owner/repo
    m = re.match(r"git@github\.com:([^/]+)/(.+)$", url)
    if m:
        return m.group(1), m.group(2)
    # HTTPS : https://github.com/owner/repo
    m = re.match(r"https?://github\.com/([^/]+)/(.+)$", url)
    if m:
        return m.group(1), m.group(2)
    return None


def detect_github_repo(repo_path: str) -> tuple[str, str] | None:
    """
    Lit l'URL du remote 'origin' depuis le repo local et retourne (owner, repo_name).
    Retourne None si pas de remote GitHub.
    """
    try:
        result = subprocess.run(
            ["git", "remote", "get-url", "origin"],
            capture_output=True, text=True, cwd=repo_path, timeout=5
        )
        if result.returncode != 0:
            return None
        return _parse_remote_url(result.stdout)
    except Exception:
        return None


def get_repo(repo_path: str):
    """Retourne l'objet Repository PyGithub pour le projet local."""
    coords = detect_github_repo(repo_path)
    if not coords:
        raise ValueError(f"Aucun remote GitHub détecté dans {repo_path}")
    owner, name = coords
    return _get_client().get_repo(f"{owner}/{name}")


def list_open_prs(repo_path: str) -> list[dict]:
    """Liste les PRs ouvertes avec leurs infos clés."""
    repo = get_repo(repo_path)
    prs = repo.get_pulls(state="open", sort="updated", direction="desc")
    result = []
    for pr in prs[:20]:  # max 20
        result.append({
            "number": pr.number,
            "title": pr.title,
            "author": pr.user.login,
            "branch": pr.head.ref,
            "base": pr.base.ref,
            "changed_files": pr.changed_files,
            "additions": pr.additions,
            "deletions": pr.deletions,
            "url": pr.html_url,
            "draft": pr.draft,
            "created_at": pr.created_at.isoformat(),
        })
    return result


def get_pr_for_review(repo_path: str, pr_number: int) -> dict:
    """
    Récupère tout ce qu'il faut pour faire une review :
    description, diff par fichier, commentaires existants.
    Tronque le diff si trop grand.
    """
    repo = get_repo(repo_path)
    pr = repo.get_pull(pr_number)

    # Fichiers modifiés + diff
    files_info = []
    total_chars = 0
    for f in pr.get_files():
        patch = f.patch or ""
        entry = (
            f"### {f.filename} (+{f.additions}/-{f.deletions})\n"
            f"```\n{patch}\n```"
        )
        if total_chars + len(entry) > _MAX_DIFF_CHARS:
            files_info.append(f"### {f.filename} (+{f.additions}/-{f.deletions})\n[diff tronqué — trop grand]")
            break
        files_info.append(entry)
        total_chars += len(entry)

    # Commentaires existants (max 10)
    comments = []
    for c in list(pr.get_review_comments())[:10]:
        comments.append(f"**{c.user.login}** sur `{c.path}`:\n{c.body[:300]}")

    return {
        "number": pr.number,
        "title": pr.title,
        "author": pr.user.login,
        "body": pr.body or "(pas de description)",
        "base": pr.base.ref,
        "head": pr.head.ref,
        "diff": "\n\n".join(files_info),
        "existing_comments": comments,
        "url": pr.html_url,
        "changed_files": pr.changed_files,
        "additions": pr.additions,
        "deletions": pr.deletions,
    }


def post_pr_comment(repo_path: str, pr_number: int, comment: str) -> str:
    """Poste un commentaire général sur une PR."""
    try:
        repo = get_repo(repo_path)
        pr = repo.get_pull(pr_number)
        pr.create_issue_comment(comment)
        return f"✅ Commentaire posté sur PR #{pr_number}"
    except GithubException as e:
        return f"❌ Erreur GitHub : {e.data.get('message', str(e))}"


def approve_pr(repo_path: str, pr_number: int, comment: str = "") -> str:
    """Approuve une PR."""
    try:
        repo = get_repo(repo_path)
        pr = repo.get_pull(pr_number)
        pr.create_review(body=comment, event="APPROVE")
        return f"✅ PR #{pr_number} approuvée"
    except GithubException as e:
        return f"❌ Erreur GitHub : {e.data.get('message', str(e))}"


def request_changes(repo_path: str, pr_number: int, comment: str) -> str:
    """Demande des modifications sur une PR."""
    try:
        repo = get_repo(repo_path)
        pr = repo.get_pull(pr_number)
        pr.create_review(body=comment, event="REQUEST_CHANGES")
        return f"✅ Modifications demandées sur PR #{pr_number}"
    except GithubException as e:
        return f"❌ Erreur GitHub : {e.data.get('message', str(e))}"

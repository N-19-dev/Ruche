"""
Recherche automatique de projets sur le Mac par nom de dossier.
Cherche dans les emplacements courants, vérifie que c'est un repo git.
"""

import logging
from pathlib import Path

logger = logging.getLogger(__name__)

# Emplacements courants sur un Mac, dans l'ordre de priorité
_SEARCH_ROOTS = [
    "~/Documents",
    "~/Developer",
    "~/Desktop",
    "~/Projects",
    "~/projects",
    "~/Code",
    "~/code",
    "~/dev",
    "~/src",
    "~",
]


def _is_git_repo(path: Path) -> bool:
    return (path / ".git").exists()


def _detect_stack(path: Path) -> str:
    """Détecte la stack technique depuis les fichiers de config."""
    indicators = {
        "package.json": "Node.js",
        "pyproject.toml": "Python",
        "requirements.txt": "Python",
        "Cargo.toml": "Rust",
        "go.mod": "Go",
        "pom.xml": "Java/Maven",
        "build.gradle": "Java/Gradle",
        "composer.json": "PHP",
        "Gemfile": "Ruby",
    }
    found = []
    for filename, stack in indicators.items():
        if (path / filename).exists() and stack not in found:
            found.append(stack)

    # Affine Node.js
    if "Node.js" in found and (path / "package.json").exists():
        try:
            import json
            pkg = json.loads((path / "package.json").read_text())
            deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
            if "react" in deps:
                found = [s if s != "Node.js" else "React/Node.js" for s in found]
            elif "next" in deps:
                found = [s if s != "Node.js" else "Next.js" for s in found]
            elif "express" in deps:
                found = [s if s != "Node.js" else "Express/Node.js" for s in found]
        except Exception:
            pass

    return ", ".join(found) if found else "Inconnu"


def find_project(folder_name: str) -> list[dict]:
    """
    Recherche un dossier par nom sur le Mac.
    Retourne une liste de candidats : [{path, stack, is_git}]
    """
    folder_name = folder_name.strip().rstrip("/")
    candidates = []
    seen = set()

    for root_str in _SEARCH_ROOTS:
        root = Path(root_str).expanduser()
        if not root.exists():
            continue

        # Cherche dans les enfants directs (profondeur 1)
        target = root / folder_name
        if target.exists() and target.is_dir() and str(target) not in seen:
            seen.add(str(target))
            candidates.append({
                "path": str(target),
                "stack": _detect_stack(target),
                "is_git": _is_git_repo(target),
            })

        # Cherche aussi dans les sous-dossiers directs de root (profondeur 2)
        # ex: ~/Documents/perso/mon-projet
        try:
            for child in root.iterdir():
                if not child.is_dir():
                    continue
                target2 = child / folder_name
                if target2.exists() and target2.is_dir() and str(target2) not in seen:
                    seen.add(str(target2))
                    candidates.append({
                        "path": str(target2),
                        "stack": _detect_stack(target2),
                        "is_git": _is_git_repo(target2),
                    })
        except PermissionError:
            continue

    # Trie : repos git en premier
    candidates.sort(key=lambda c: (not c["is_git"], c["path"]))
    return candidates

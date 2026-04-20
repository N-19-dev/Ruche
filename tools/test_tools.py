"""Lance les tests du projet."""

from tools.shell_tools import run_command


def run_tests(repo_path: str, test_cmd: list[str] | None = None) -> str:
    """
    Exécute la suite de tests du projet.
    Détecte automatiquement pytest ou npm test si test_cmd est None.
    """
    import os
    from pathlib import Path

    if test_cmd:
        return run_command(test_cmd, cwd=repo_path)

    # Auto-détection
    base = Path(repo_path)
    if (base / "package.json").exists():
        return run_command(["npm", "test", "--", "--watchAll=false"], cwd=repo_path)

    # Par défaut : pytest
    return run_command(["pytest", "--tb=short", "-q"], cwd=repo_path)

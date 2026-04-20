"""Commandes shell sécurisées pour les agents."""

import subprocess
import logging

logger = logging.getLogger(__name__)

# Whitelist des binaires autorisés
ALLOWED_BINS = {
    "git", "npm", "npx", "node",
    "pip", "pip3", "python", "python3",
    "pytest", "ruff", "black", "mypy", "flake8",
    "eslint", "prettier",
    "cargo", "go",
    "make",
}


def run_command(cmd: list[str], cwd: str = ".") -> str:
    """
    Lance une commande shell dans le répertoire du projet.
    Seuls les binaires de la whitelist sont autorisés.
    """
    if not cmd:
        return "Commande vide."

    binary = cmd[0]
    if binary not in ALLOWED_BINS:
        return (
            f"Commande '{binary}' non autorisée.\n"
            f"Autorisées : {', '.join(sorted(ALLOWED_BINS))}"
        )

    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            cwd=cwd,
            timeout=120,
        )
        output = result.stdout + result.stderr
        if len(output) > 3000:
            output = output[:3000] + "\n... (tronqué)"
        return output or "(pas de sortie)"
    except subprocess.TimeoutExpired:
        return f"Timeout (120s) : {' '.join(cmd)}"
    except FileNotFoundError:
        return f"Binaire '{binary}' non trouvé sur ce système."
    except Exception as e:
        logger.exception(f"run_command {cmd}")
        return f"Erreur : {e}"

"""
Review tools — Capacités extraites des plugins Claude Code (security-review, code-review, gstack/cso, gstack/health).

- run_security_review()       → Claude, post-commit, vulnérabilités HIGH-CONFIDENCE
- run_code_review()           → Groq (gratuit), bugs évidents dans le diff
- run_health_check()          → Shell uniquement, dashboard qualité (ruff, mypy, pytest)
- run_weekly_security_audit() → Claude, audit profond hebdomadaire du codebase
"""

import logging
import subprocess
from pathlib import Path

import llm_router

logger = logging.getLogger(__name__)


# ─── Prompts ──────────────────────────────────────────────────────────────────

_SECURITY_PROMPT = """Tu es un ingénieur sécurité senior. Analyse ce diff Git pour détecter des vulnérabilités à HAUTE CONFIANCE.

RÈGLES STRICTES :
- Signale UNIQUEMENT les vulnérabilités avec >80% de confiance d'exploitabilité réelle
- IGNORE : DOS, rate limiting, problèmes théoriques, fichiers de tests

CATÉGORIES À EXAMINER :
- Injection SQL ou de commandes shell via input utilisateur non sanitisé
- Bypass d'authentification ou d'autorisation
- Clés API, mots de passe ou tokens directement dans le code source
- Désérialisation non sécurisée (modules de sérialisation Python sans validation)
- Path traversal dans les opérations fichiers
- Rendu HTML non échappé pouvant mener à XSS
- Exposition de données personnelles (PII) dans les logs

DIFF :
{diff}

FORMAT DE RÉPONSE :
- Si aucun problème critique → réponds exactement : CLEAN
- Sinon → liste les findings (max 5) :
  * `fichier.py:42` — SEVERITY: HIGH — Description courte — Fix recommandé

Mieux vaut rater un problème théorique que générer du bruit inutile."""


_CODE_REVIEW_PROMPT = """Tu es un senior dev. Review ce diff avant commit. FOCUS : bugs réels uniquement.

TÂCHE : {task_title}

Examine UNIQUEMENT :
1. Bugs évidents (valeur None non gérée, index hors limites, boucle infinie)
2. Logique incorrecte par rapport à la description de la tâche
3. Cas limites non gérés causant des crashs en production

DIFF :
{diff}

FORMAT :
- Si aucun bug → réponds exactement : LGTM
- Sinon → liste (max 3 bugs) : `fichier:ligne` — description courte"""


_WEEKLY_AUDIT_PROMPT = """Tu es le Chief Security Officer. Effectue un audit de sécurité hebdomadaire de ce codebase Python.

REPO : {repo_path}
FICHIERS : {file_list}

EXTRAIT DU CODE :
{code_sample}

AUDIT REQUIS :
1. Credentials hardcodés dans le code source
2. Dépendances obsolètes ou avec vulnérabilités connues (requirements.txt)
3. Input utilisateur non validé (messages Telegram, API externe)
4. Construction dynamique de commandes shell (injection de commandes)
5. Prompt injection LLM (input utilisateur injecté sans filtrage dans les prompts)
6. Permissions de fichiers ou d'accès trop larges

FORMAT : Rapport markdown avec sections HIGH / MEDIUM / INFO.
Si aucun problème critique → première ligne : CLEAN"""


# ─── Security Review (post-commit, Claude) ────────────────────────────────────

async def run_security_review(diff: str, project_name: str | None) -> str | None:
    """
    Analyse sécurité d'un diff. Utilise Claude (précis, critique).
    Appelé par le Builder après chaque commit Claude.
    Retourne les findings ou None si clean.
    """
    if not diff or len(diff.strip()) < 100:
        return None

    prompt = _SECURITY_PROMPT.format(diff=diff[:6000])

    try:
        result = await llm_router.call_claude(
            messages=[{"role": "user", "content": prompt}],
            system="Tu es un security engineer. Sois précis et concis. Minimise les faux positifs.",
            max_tokens=1024,
            agent="builder",
            project=project_name,
            request_summary="security review",
        )
        text = next(
            (block.text for block in result.content if hasattr(block, "text")),
            "CLEAN"
        )
        stripped = text.strip()
        if stripped.upper() == "CLEAN" or not stripped:
            return None
        return stripped

    except Exception as e:
        logger.warning(f"review_tools: security review failed: {e}")
        return None


# ─── Code Review (Groq, gratuit) ──────────────────────────────────────────────

async def run_code_review(diff: str, task_title: str, project_name: str | None) -> str | None:
    """
    Revue de code rapide via Groq (gratuit).
    Détecte les bugs évidents dans le diff.
    Retourne les issues ou None si ok.
    """
    if not diff or len(diff.strip()) < 100:
        return None

    prompt = _CODE_REVIEW_PROMPT.format(task_title=task_title, diff=diff[:4000])

    try:
        result = await llm_router.call_groq(
            messages=[{"role": "user", "content": prompt}],
            task_type="code_review",
            system="Tu es un senior dev. Review de code concis, bugs seulement.",
            max_tokens=512,
            agent="builder",
            project=project_name,
            request_summary=f"code review: {task_title[:30]}",
        )
        if not result or "lgtm" in result.lower():
            return None
        return result.strip()

    except Exception as e:
        logger.warning(f"review_tools: code review failed: {e}")
        return None


# ─── Health Check (shell uniquement, sans LLM) ────────────────────────────────

_HEALTH_TOOLS = [
    ("ruff",   ["ruff", "check", ".", "--quiet"], ["error", "Found"]),
    ("mypy",   ["mypy", ".", "--ignore-missing-imports", "--no-error-summary", "--quiet"], ["error:"]),
    ("pytest", ["pytest", "-q", "--tb=no", "-x", "--no-header"], ["FAILED", "ERROR", " error"]),
]


def run_health_check(repo_path: str) -> dict:
    """
    Dashboard qualité code — shell uniquement, pas de LLM.
    Retourne : {score: float, issues: list[str], details: dict[str, str]}
    Score : 0-10 (10 = tout passe)
    """
    if not Path(repo_path).exists():
        return {"score": 0.0, "issues": ["Repo introuvable"], "details": {}}

    issues: list[str] = []
    details: dict[str, str] = {}
    passed = 0

    for label, cmd, error_indicators in _HEALTH_TOOLS:
        try:
            result = subprocess.run(
                cmd, cwd=repo_path,
                capture_output=True, text=True, timeout=60
            )
            output = (result.stdout + result.stderr).strip()[:600]
            details[label] = output or "(ok)"

            has_error = result.returncode != 0 or any(ind in output for ind in error_indicators)
            if has_error:
                error_lines = [l for l in output.splitlines() if any(ind in l for ind in error_indicators)]
                n = len(error_lines) or 1
                issues.append(f"{label} : {n} problème(s)")
            else:
                passed += 1

        except FileNotFoundError:
            details[label] = "outil non installé (skip)"
            passed += 1  # Pas de pénalité si l'outil est absent
        except subprocess.TimeoutExpired:
            details[label] = "timeout (60s)"
            issues.append(f"{label} : timeout")
        except Exception as e:
            details[label] = str(e)

    total = len(_HEALTH_TOOLS)
    score = round((passed / total) * 10, 1) if total > 0 else 10.0
    return {"score": score, "issues": issues, "details": details}


# ─── Weekly Security Audit (Claude, profond) ──────────────────────────────────

async def run_weekly_security_audit(repo_path: str, project_name: str | None) -> str | None:
    """
    Audit sécurité hebdomadaire du codebase complet.
    Plus profond que run_security_review (fichiers entiers, pas juste un diff).
    Retourne le rapport ou None si propre.
    """
    if not Path(repo_path).exists():
        return None

    try:
        py_files = [
            str(f.relative_to(repo_path))
            for f in Path(repo_path).rglob("*.py")
            if ".venv" not in str(f) and "__pycache__" not in str(f)
        ]
        file_list = "\n".join(py_files[:50])

        code_sample = ""
        for fname in ["requirements.txt", "config.py", ".env.example"]:
            fpath = Path(repo_path) / fname
            if fpath.exists():
                content = fpath.read_text(encoding="utf-8", errors="ignore")[:800]
                code_sample += f"\n### {fname}\n{content}\n"

        for fname in py_files[:8]:
            fpath = Path(repo_path) / fname
            try:
                content = fpath.read_text(encoding="utf-8", errors="ignore")[:500]
                code_sample += f"\n### {fname}\n{content}\n"
            except Exception:
                pass

        prompt = _WEEKLY_AUDIT_PROMPT.format(
            repo_path=repo_path,
            file_list=file_list,
            code_sample=code_sample[:5000],
        )

        result = await llm_router.call_claude(
            messages=[{"role": "user", "content": prompt}],
            system="Tu es un CSO expert. Rapport concis, priorités claires, zéro bruit.",
            max_tokens=2048,
            agent="watcher",
            project=project_name,
            request_summary="weekly security audit",
        )
        text = next(
            (block.text for block in result.content if hasattr(block, "text")),
            ""
        )
        stripped = text.strip()
        if not stripped or stripped.upper().startswith("CLEAN"):
            return None
        return stripped

    except Exception as e:
        logger.warning(f"review_tools: weekly audit failed: {e}")
        return None

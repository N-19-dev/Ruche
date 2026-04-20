"""
Résumés glissants de conversation via Groq (gratuit).
Compresse l'historique Telegram toutes les SUMMARY_EVERY tours
pour éviter de renvoyer tout le contexte à chaque appel Claude.
"""

import logging

import llm_router

logger = logging.getLogger(__name__)

# Déclenche un résumé tous les N tours (1 tour = 1 message user + 1 réponse assistant)
SUMMARY_EVERY = 4

_SYSTEM = (
    "Tu es un assistant qui résume des conversations. "
    "Résume de façon dense et factuelle : décisions prises, tâches créées, "
    "actions effectuées, problèmes rencontrés. "
    "Pas de formules de politesse. Maximum 300 mots."
)


def _count_turns(history: list[dict]) -> int:
    """Compte le nombre de tours utilisateur dans l'historique."""
    return sum(1 for m in history if m.get("role") == "user" and isinstance(m.get("content"), str))


async def maybe_summarize(history: list[dict]) -> list[dict]:
    """
    Si l'historique dépasse SUMMARY_EVERY tours, le compresse via Groq.
    Retourne un nouvel historique avec un message système de résumé en tête.

    Structure retournée :
      [{"role": "user", "content": "[RÉSUMÉ CONVERSATION PRÉCÉDENTE]\n..."},
       {"role": "assistant", "content": "Compris."},
       ... derniers 4 tours ...]
    """
    turns = _count_turns(history)
    if turns < SUMMARY_EVERY:
        return history

    logger.info(f"Summarizer : {turns} tours → compression en cours")

    # Formate l'historique en texte brut pour Groq
    lines = []
    for m in history:
        role = m.get("role", "")
        content = m.get("content", "")
        if isinstance(content, str):
            lines.append(f"{role.upper()} : {content}")
        elif isinstance(content, list):
            # Tool results ou blocs Claude — on les ignore dans le résumé
            lines.append(f"{role.upper()} : [appels d'outils]")

    conversation_text = "\n\n".join(lines)

    try:
        summary = await llm_router.call_groq(
            messages=[{
                "role": "user",
                "content": f"Résume cette conversation :\n\n{conversation_text}"
            }],
            task_type="watcher_summary",  # groq_fast — llama-3.1-8b
            system=_SYSTEM,
            max_tokens=512,
            agent="summarizer",
            request_summary="résumé conversation",
        )
    except Exception:
        logger.exception("Summarizer : erreur Groq")
        return history  # fallback : on garde l'historique tel quel

    # Nouvel historique : résumé + 4 derniers tours (pour le contexte immédiat)
    last_turns = _keep_last_turns(history, n=4)
    compressed = [
        {"role": "user", "content": f"[RÉSUMÉ DE LA CONVERSATION PRÉCÉDENTE]\n{summary}"},
        {"role": "assistant", "content": "Compris, je reprends le contexte."},
        *last_turns,
    ]

    logger.info(f"Summarizer : {len(history)} messages → {len(compressed)} messages")
    return compressed


def _keep_last_turns(history: list[dict], n: int) -> list[dict]:
    """Garde les n derniers tours complets (user + assistant)."""
    turns = []
    current: list[dict] = []

    for msg in reversed(history):
        current.insert(0, msg)
        if msg.get("role") == "user" and isinstance(msg.get("content"), str):
            turns.insert(0, current)
            current = []
            if len(turns) >= n:
                break

    # Aplatit
    return [msg for turn in turns for msg in turn]

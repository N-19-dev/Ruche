"""
Module de notification Telegram centralisé.
Utilisé par tous les agents pour envoyer des messages et des boutons d'approbation.
"""

import logging
from typing import Callable, Awaitable

logger = logging.getLogger(__name__)

# Fonctions injectées au démarrage depuis main.py
_send_text: Callable[[str], Awaitable[None]] | None = None
_send_keyboard: Callable[[str, object], Awaitable[None]] | None = None
_send_cost: Callable[[str], Awaitable[None]] | None = None
_send_photo: Callable[[str, str], Awaitable[None]] | None = None


def set_send_fns(
    text_fn: Callable[[str], Awaitable[None]],
    keyboard_fn: Callable[[str, object], Awaitable[None]] | None = None,
    cost_fn: Callable[[str], Awaitable[None]] | None = None,
    photo_fn: Callable[[str, str], Awaitable[None]] | None = None,
):
    """Injecte les fonctions d'envoi depuis le bot Telegram."""
    global _send_text, _send_keyboard, _send_cost, _send_photo
    _send_text = text_fn
    _send_keyboard = keyboard_fn
    _send_cost = cost_fn
    _send_photo = photo_fn


async def notify(text: str):
    """Envoie un message texte simple."""
    if _send_text:
        try:
            await _send_text(text)
        except Exception:
            logger.exception("Erreur notify()")
    else:
        logger.warning(f"notify() appelé sans send_fn : {text[:100]}")


async def notify_approval(approval_id: int, text: str):
    """
    Envoie un message avec les boutons [Oui] [Non] [Oui pour cette fois].
    Importe le keyboard builder depuis handlers pour éviter la dépendance circulaire.
    """
    from bot.handlers import make_approval_keyboard
    keyboard = make_approval_keyboard(approval_id)

    if _send_keyboard:
        try:
            await _send_keyboard(text, keyboard)
        except Exception:
            logger.exception("Erreur notify_approval()")
    elif _send_text:
        # Fallback sans boutons
        await _send_text(f"{text}\n\n(Réponds 'oui {approval_id}' ou 'non {approval_id}')")
    else:
        logger.warning(f"notify_approval() appelé sans send_fn")


async def notify_cost(text: str):
    """Envoie une notification de coût vers le chat dédié (ou le chat principal en fallback)."""
    fn = _send_cost or _send_text
    if fn:
        try:
            await fn(text)
        except Exception:
            logger.exception("Erreur notify_cost()")


async def notify_photo(photo_path: str, caption: str = ""):
    """Envoie un screenshot (photo) vers le chat principal."""
    if _send_photo:
        try:
            await _send_photo(photo_path, caption)
        except Exception:
            logger.exception("Erreur notify_photo()")
    elif _send_text:
        await _send_text(f"📸 {caption}\n(envoi de photo non configuré)")

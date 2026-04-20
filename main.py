import asyncio
import logging
import sys
from telegram.ext import ContextTypes

from config import LOG_LEVEL, TELEGRAM_BOT_TOKEN, ANTHROPIC_API_KEY, TELEGRAM_ALLOWED_USER_ID, TELEGRAM_COST_CHAT_ID, TELEGRAM_COST_BOT_TOKEN
from database.db import init_db
from bot.telegram_bot import build_application
from bot import notifier


logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger(__name__)


def check_config():
    errors = []
    if not TELEGRAM_BOT_TOKEN:
        errors.append("TELEGRAM_BOT_TOKEN manquant dans .env")
    if not ANTHROPIC_API_KEY:
        errors.append("ANTHROPIC_API_KEY manquant dans .env")
    if not TELEGRAM_ALLOWED_USER_ID:
        errors.append("TELEGRAM_ALLOWED_USER_ID manquant dans .env")
    if errors:
        for e in errors:
            logger.error(e)
        sys.exit(1)


async def _watcher_job(context: ContextTypes.DEFAULT_TYPE):
    """Cron horaire : lance le Watcher sur le projet actif."""
    from agents.watcher import run_watcher_and_notify
    await run_watcher_and_notify()


async def _daily_recap_job(context: ContextTypes.DEFAULT_TYPE):
    """Cron quotidien (21h) : résumé de la journée envoyé proactivement."""
    from agents.admin import run_admin
    try:
        response, _ = await run_admin(
            "Génère le résumé quotidien : ce qui a été fait aujourd'hui, coûts, état du projet, points d'attention.",
            [],
        )
        await notifier.notify(f"📋 *Résumé quotidien*\n\n{response}")
    except Exception:
        logger.exception("Erreur résumé quotidien")


async def _expire_approvals_job(context: ContextTypes.DEFAULT_TYPE):
    """Cron toutes les 15 min : rejette les approbations expirées sans réponse."""
    from database.db import expire_pending_approvals
    from config import APPROVAL_TIMEOUT_HOURS
    try:
        expired = await expire_pending_approvals(default_action="rejected")
        for approval in expired:
            msg = (
                f"⏱ *Approbation #{approval['id']} expirée* (délai {APPROVAL_TIMEOUT_HOURS}h)\n"
                f"Action : `{approval['action_type']}` — {approval['description']}\n"
                f"Décision par défaut : ❌ Refusée"
            )
            await notifier.notify(msg)
            logger.info(f"Approbation #{approval['id']} expirée → rejetée automatiquement")
    except Exception:
        logger.exception("Erreur expiration approbations")


async def main():
    check_config()

    logger.info("Initialisation de la base de données...")
    await init_db()

    logger.info("Démarrage du bot Telegram...")
    app = build_application()

    await app.initialize()

    # Injecte les fonctions d'envoi dans le notifier centralisé
    async def _send_text(text: str):
        await app.bot.send_message(
            chat_id=TELEGRAM_ALLOWED_USER_ID,
            text=text,
            parse_mode="Markdown",
        )

    async def _send_with_keyboard(text: str, keyboard):
        await app.bot.send_message(
            chat_id=TELEGRAM_ALLOWED_USER_ID,
            text=text,
            reply_markup=keyboard,
            parse_mode="Markdown",
        )

    # Bot dédié aux coûts (token séparé si configuré, sinon bot principal)
    _cost_chat_id = TELEGRAM_COST_CHAT_ID or TELEGRAM_ALLOWED_USER_ID
    if TELEGRAM_COST_BOT_TOKEN:
        from telegram import Bot as TelegramBot
        _cost_bot = TelegramBot(token=TELEGRAM_COST_BOT_TOKEN)

        async def _send_cost_text(text: str):
            await _cost_bot.send_message(
                chat_id=_cost_chat_id,
                text=text,
                parse_mode="Markdown",
            )
    else:
        async def _send_cost_text(text: str):
            await app.bot.send_message(
                chat_id=_cost_chat_id,
                text=text,
                parse_mode="Markdown",
            )

    async def _send_photo(photo_path: str, caption: str = ""):
        with open(photo_path, "rb") as f:
            await app.bot.send_photo(
                chat_id=TELEGRAM_ALLOWED_USER_ID,
                photo=f,
                caption=caption,
            )

    notifier.set_send_fns(_send_text, _send_with_keyboard, cost_fn=_send_cost_text, photo_fn=_send_photo)

    # Résumé quotidien à 21h
    from datetime import time as dt_time
    app.job_queue.run_daily(_daily_recap_job, time=dt_time(hour=21, minute=0), name="daily_recap")

    # Expiration des approbations : toutes les 15 minutes
    app.job_queue.run_repeating(_expire_approvals_job, interval=900, first=60, name="expire_approvals")

    await app.start()
    await app.updater.start_polling(drop_pending_updates=True)

    logger.info("Ruche est en ligne. Ctrl+C pour arrêter.")
    try:
        await asyncio.Event().wait()
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        logger.info("Arrêt...")
        await app.updater.stop()
        await app.stop()
        await app.shutdown()


if __name__ == "__main__":
    asyncio.run(main())

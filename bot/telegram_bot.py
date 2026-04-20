import logging
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)
from config import TELEGRAM_BOT_TOKEN
from bot.handlers import (
    cmd_start,
    cmd_projects,
    cmd_status,
    cmd_recap,
    cmd_log,
    cmd_perms,
    cmd_switch,
    cmd_pause,
    cmd_help,
    cmd_costs,
    cmd_budget,
    cmd_watcher,
    handle_message,
    handle_approval_callback,
)

logger = logging.getLogger(__name__)


def build_application() -> Application:
    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("projects", cmd_projects))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("recap", cmd_recap))
    app.add_handler(CommandHandler("log", cmd_log))
    app.add_handler(CommandHandler("perms", cmd_perms))
    app.add_handler(CommandHandler("switch", cmd_switch))
    app.add_handler(CommandHandler("pause", cmd_pause))
    app.add_handler(CommandHandler("costs", cmd_costs))
    app.add_handler(CommandHandler("budget", cmd_budget))
    app.add_handler(CommandHandler("watcher", cmd_watcher))

    app.add_handler(CallbackQueryHandler(handle_approval_callback, pattern=r"^approve:"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    return app


def build_cost_application(token: str) -> Application:
    """Bot dédié aux coûts : répond aux requêtes /costs, /budget et messages libres."""
    from costs.tracker import format_costs_message, format_budget_message

    async def _cost_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
        period = (context.args[0] if context.args else "month").lower()
        msg = await format_costs_message(period)
        await update.message.reply_text(msg, parse_mode="Markdown")

    async def _budget_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
        msg = await format_budget_message()
        await update.message.reply_text(msg, parse_mode="Markdown")

    async def _cost_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Répond à n'importe quel message texte avec le résumé des coûts."""
        text = (update.message.text or "").lower()
        if any(w in text for w in ("budget", "reste", "restant", "limit")):
            msg = await format_budget_message()
        elif any(w in text for w in ("aujourd", "today", "jour")):
            msg = await format_costs_message("today")
        elif any(w in text for w in ("semaine", "week")):
            msg = await format_costs_message("week")
        else:
            msg = await format_costs_message("month")
        await update.message.reply_text(msg, parse_mode="Markdown")

    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("costs", _cost_cmd))
    app.add_handler(CommandHandler("budget", _budget_cmd))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, _cost_message))

    return app

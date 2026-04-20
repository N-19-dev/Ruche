import asyncio
import logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes
from telegram.constants import ParseMode

from config import TELEGRAM_ALLOWED_USER_ID
from agents.admin import run_admin
from database import db
from costs.tracker import format_costs_message, format_budget_message
from memory.summarizer import maybe_summarize
from memory import store as memory_store

logger = logging.getLogger(__name__)



def _is_authorized(update: Update) -> bool:
    user_id = update.effective_user.id if update.effective_user else 0
    return user_id == TELEGRAM_ALLOWED_USER_ID


async def _send_long(update: Update, text: str):
    """Send text, splitting at 4096 chars if necessary."""
    max_len = 4096
    for i in range(0, len(text), max_len):
        await update.message.reply_text(
            text[i:i + max_len],
            parse_mode=ParseMode.MARKDOWN,
        )


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_authorized(update):
        return
    await update.message.reply_text(
        "👋 Bonjour ! Je suis l'Agent Admin de **Ruche**.\n\n"
        "Commandes disponibles :\n"
        "/projects — liste des projets\n"
        "/status — état du projet actif\n"
        "/recap — résumé 24h\n"
        "/log — actions récentes\n"
        "/perms — permissions\n"
        "/help — aide\n\n"
        "Ou envoyez-moi simplement votre demande en langage naturel.",
        parse_mode=ParseMode.MARKDOWN,
    )


async def cmd_projects(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_authorized(update):
        return
    response, history = await run_admin("/projects — liste tous les projets", await _get_history(update))
    await _set_history(update, _compress_history(history))
    await _send_long(update, response)


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_authorized(update):
        return
    response, history = await run_admin("/status — état détaillé du projet actif", await _get_history(update))
    await _set_history(update, _compress_history(history))
    await _send_long(update, response)


async def cmd_recap(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_authorized(update):
        return
    response, history = await run_admin(
        "Donne-moi un résumé des dernières 24 heures : ce qui a été fait, ce qui est en cours, les décisions prises, ce qui est en attente.",
        await _get_history(update),
    )
    await _set_history(update, _compress_history(history))
    await _send_long(update, response)


async def cmd_log(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_authorized(update):
        return
    response, history = await run_admin("/log — voir les actions récentes des agents", await _get_history(update))
    await _set_history(update, _compress_history(history))
    await _send_long(update, response)


async def cmd_perms(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_authorized(update):
        return
    response, history = await run_admin("/perms — voir les permissions actuelles de tous les agents", await _get_history(update))
    await _set_history(update, _compress_history(history))
    await _send_long(update, response)


async def cmd_switch(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_authorized(update):
        return
    args = context.args
    if not args:
        projects = await db.get_all_projects()
        if not projects:
            await update.message.reply_text("Aucun projet disponible.")
            return
        names = "\n".join(f"• {p['name']}" for p in projects)
        await update.message.reply_text(f"Projets disponibles :\n{names}\n\nUsage : /switch <nom>")
        return
    project_name = " ".join(args)
    response, history = await run_admin(f"Change le projet actif vers : {project_name}", await _get_history(update))
    await _set_history(update, _compress_history(history))
    await _send_long(update, response)


async def cmd_pause(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_authorized(update):
        return
    args = context.args
    if not args:
        await update.message.reply_text("Usage : /pause <agent>\nAgents : planner, builder, watcher")
        return
    agent_name = args[0].lower()
    response, history = await run_admin(f"Mets en pause l'agent {agent_name}", await _get_history(update))
    await _set_history(update, _compress_history(history))
    await _send_long(update, response)


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_authorized(update):
        return
    await update.message.reply_text(
        "**Commandes Ruche :**\n\n"
        "/projects — liste tous les projets\n"
        "/status — état détaillé du projet actif\n"
        "/recap — résumé des dernières 24h\n"
        "/switch <nom> — changer de projet actif\n"
        "/log — actions récentes des agents\n"
        "/pause <agent> — mettre un agent en pause\n"
        "/perms — voir les permissions actuelles\n\n"
        "Vous pouvez aussi écrire en langage naturel.",
        parse_mode=ParseMode.MARKDOWN,
    )


async def cmd_watcher(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_authorized(update):
        return
    await update.message.reply_text("🔍 Lancement du Watcher...")
    from agents.watcher import run_watcher
    from database import db
    project = await db.get_active_project()
    alert = await run_watcher(project)
    if alert:
        await _send_long(update, alert)
    else:
        await update.message.reply_text("✅ Aucun problème détecté.")


async def cmd_costs(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_authorized(update):
        return
    args = context.args
    period = "month"
    if args:
        arg = args[0].lower()
        if arg in ("aujourd'hui", "today", "jour"):
            period = "today"
        elif arg in ("semaine", "week"):
            period = "week"
    msg = await format_costs_message(period)
    await update.message.reply_text(f"```\n{msg}\n```", parse_mode=ParseMode.MARKDOWN)


async def cmd_budget(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_authorized(update):
        return
    msg = await format_budget_message()
    await update.message.reply_text(f"```\n{msg}\n```", parse_mode=ParseMode.MARKDOWN)


# Mots-clés qui déclenchent les commandes coûts sans passer par Claude
_COST_KEYWORDS = {"coûts", "couts", "costs", "coût", "cout", "cost"}
_BUDGET_KEYWORDS = {"budget"}
_TODAY_HINTS = {"aujourd'hui", "today", "journée"}
_WEEK_HINTS = {"semaine", "week"}


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_authorized(update):
        return
    user_text = update.message.text or ""
    stripped = user_text.strip()
    if not stripped:
        return

    lower = stripped.lower()
    words = set(lower.split())

    # Raccourcis directs : affichage coûts sans appel Claude
    if words & _COST_KEYWORDS:
        period = "today" if words & _TODAY_HINTS else ("week" if words & _WEEK_HINTS else "month")
        msg = await format_costs_message(period)
        await update.message.reply_text(f"```\n{msg}\n```", parse_mode=ParseMode.MARKDOWN)
        return

    if words & _BUDGET_KEYWORDS and not (words - _BUDGET_KEYWORDS - {"le", "mon", "du", "restant"}):
        msg = await format_budget_message()
        await update.message.reply_text(f"```\n{msg}\n```", parse_mode=ParseMode.MARKDOWN)
        return

    # Envoie un message visible immédiatement pour que l'utilisateur sache que ça traite
    thinking_msg = await update.message.reply_text("⏳ Je réfléchis...")

    # Maintient l'indicateur "typing" actif (il expire après ~5s sur Telegram)
    stop_typing = asyncio.Event()

    async def keep_typing():
        while not stop_typing.is_set():
            try:
                await context.bot.send_chat_action(update.effective_chat.id, "typing")
            except Exception:
                pass
            await asyncio.sleep(4)

    typing_task = asyncio.create_task(keep_typing())

    _tool_steps: list[str] = []

    async def on_tool_call(tool_name: str):
        """Édite le message de statut pour montrer l'outil en cours + le compteur d'étapes."""
        _TOOL_LABELS = {
            "dispatch_to_planner": "📋 Planner",
            "execute_task": "🔨 Builder",
            "get_tasks": "📋 Tâches",
            "get_project_status": "🔍 Statut projet",
            "get_projects": "📁 Projets",
            "get_recent_actions": "📜 Logs",
            "find_and_register_project": "🔍 Recherche projet",
            "list_prs": "🔍 PRs GitHub",
            "review_pr": "🔍 Revue de code",
            "notion_write": "📝 Notion",
            "evaluate_and_approve": "⚖️ Évaluation risque",
            "git_status": "📂 git status",
            "git_branch": "📂 git branch",
            "git_log": "📂 git log",
            "git_diff": "📂 git diff",
            "git_commit": "💾 git commit",
            "read_file": "📄 Lecture fichier",
            "list_files": "📁 Liste fichiers",
            "run_shell": "⚙️ Commande shell",
        }
        label = _TOOL_LABELS.get(tool_name, f"🔧 {tool_name}")
        _tool_steps.append(label)
        step_num = len(_tool_steps)
        steps_preview = " → ".join(_tool_steps[-3:])  # 3 dernières étapes
        try:
            await thinking_msg.edit_text(f"⏳ Étape {step_num} — {label}\n`{steps_preview}`", parse_mode="Markdown")
        except Exception:
            pass

    try:
        history = await _get_history(update)
        history = await maybe_summarize(history)
        response, updated_history = await run_admin(stripped, history, on_tool_call=on_tool_call)
        await _set_history(update, _compress_history(updated_history))
        # Ajouter un récap des étapes si plusieurs outils ont été utilisés
        if len(_tool_steps) > 1:
            steps_summary = " → ".join(_tool_steps)
            response = response.rstrip() + f"\n\n_{len(_tool_steps)} étapes : {steps_summary}_"
    finally:
        stop_typing.set()
        typing_task.cancel()
        try:
            await thinking_msg.delete()
        except Exception:
            pass

    if not response or not response.strip():
        response = "✅ Terminé."
    await _send_long(update, response)


async def handle_approval_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle [Oui] [Non] [Oui pour cette fois] approval buttons."""
    query = update.callback_query
    await query.answer()

    if not _is_authorized(update):
        return

    data = query.data or ""
    # Format: "approve:<id>:<decision>"  decision: yes | no | once
    parts = data.split(":")
    if len(parts) != 3 or parts[0] != "approve":
        return

    approval_id = int(parts[1])
    decision = parts[2]

    status_map = {"yes": "approved", "no": "rejected", "once": "approved_once"}
    status = status_map.get(decision, "rejected")
    await db.resolve_approval(approval_id, status)

    label = {"yes": "✅ Approuvé", "no": "❌ Refusé", "once": "✅ Approuvé pour cette fois"}.get(decision, "?")
    await query.edit_message_text(f"{query.message.text}\n\n{label}")

    # Faire évoluer la matrice de risque + stocker la décision en mémoire sémantique
    approval = await db.get_approval(approval_id)
    if approval:
        action_type = approval["action_type"]
        description = approval["description"]
        outcome = status_map.get(decision, "rejected")

        # Stocke dans ChromaDB pour référence future
        memory_store.store_decision(
            decision_id=f"approval_{approval_id}",
            text=f"{action_type} : {description}",
            action_type=action_type,
            outcome=outcome,
        )

        if decision == "yes":
            await db.evolve_risk(action_type, approved=True)
            await db.log_action("admin", "approval_resolved", f"#{approval_id} approuvé → matrice mise à jour")
        elif decision == "once":
            await db.log_action("admin", "approval_resolved", f"#{approval_id} approuvé (une fois)")
        else:
            await db.evolve_risk(action_type, approved=False)
            await db.log_action("admin", "approval_rejected", f"#{approval_id} refusé → compteur reset")


def make_approval_keyboard(approval_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ Oui", callback_data=f"approve:{approval_id}:yes"),
            InlineKeyboardButton("❌ Non", callback_data=f"approve:{approval_id}:no"),
            InlineKeyboardButton("✅ Oui pour cette fois", callback_data=f"approve:{approval_id}:once"),
        ]
    ])



def _compress_history(history: list[dict]) -> list[dict]:
    """
    Supprime les blocs tool_use et tool_result de l'historique.
    Ne garde que les messages texte (user et assistant finaux).
    Réduit drastiquement la taille de l'historique entre les conversations.
    """
    compressed = []
    for msg in history:
        role = msg.get("role", "")
        content = msg.get("content", "")

        if role == "assistant":
            # Garde seulement le texte final, pas les blocs tool_use
            if isinstance(content, list):
                texts = [b.text for b in content if hasattr(b, "text") and b.text]
                if texts:
                    compressed.append({"role": "assistant", "content": " ".join(texts)})
                # Si pas de texte (que des tool_use) → on saute ce message
            elif isinstance(content, str) and content.strip():
                compressed.append(msg)

        elif role == "user":
            # Saute les messages qui ne sont que des tool_results
            if isinstance(content, list) and all(
                isinstance(b, dict) and b.get("type") == "tool_result" for b in content
            ):
                continue
            compressed.append(msg)

    return compressed

async def _get_history(update: Update) -> list[dict]:
    uid = update.effective_user.id if update.effective_user else 0
    return await db.load_history(uid)


async def _set_history(update: Update, history: list[dict]):
    uid = update.effective_user.id if update.effective_user else 0
    await db.save_history(uid, history)

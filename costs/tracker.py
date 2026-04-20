import uuid
import logging
from datetime import datetime, timedelta
from calendar import monthrange
from database import db

logger = logging.getLogger(__name__)

# Coût en USD par million de tokens
COST_RATES: dict[str, dict[str, float]] = {
    "claude-sonnet-4-6": {"input": 3.0, "output": 15.0},
    "claude-opus-4-6": {"input": 15.0, "output": 75.0},
    "claude-haiku-4-5-20251001": {"input": 0.8, "output": 4.0},
}


def compute_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    rates = COST_RATES.get(model)
    if not rates:
        return 0.0
    return (input_tokens * rates["input"] + output_tokens * rates["output"]) / 1_000_000


async def log_call(
    agent: str,
    provider: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    task_id: str | None = None,
    project: str | None = None,
    request_summary: str = "",
) -> float:
    cost = compute_cost(model, input_tokens, output_tokens) if provider == "claude" else 0.0
    record = {
        "id": str(uuid.uuid4()),
        "timestamp": datetime.now().isoformat(),
        "agent": agent,
        "provider": provider,
        "model": model,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cost_usd": cost,
        "task_id": task_id,
        "project": project,
        "request_summary": request_summary[:50],
    }
    try:
        await db.insert_cost_log(record)
    except Exception:
        logger.exception("Erreur lors de l'enregistrement du coût")

    # Notification temps réel uniquement pour les appels payants (Claude)
    if provider == "claude" and cost > 0:
        try:
            today_rows = await get_costs(_today_start())
            today_total = sum(r["cost_usd"] for r in today_rows)
            week_rows = await get_costs(_week_start())
            week_total = sum(r["cost_usd"] for r in week_rows)
            month_rows = await get_costs(_month_start())
            month_total = sum(r["cost_usd"] for r in month_rows)

            short_model = model.replace("claude-", "").replace("-4-6", "").replace("-4-5-20251001", "")
            summary_part = f'"{request_summary[:40]}"' if request_summary else ""
            project_part = f" • {project}" if project else ""

            msg = (
                f"💰 `{agent}` • `{short_model}`{project_part}\n"
                f"↑ {input_tokens:,} / ↓ {output_tokens:,} tokens = `{_fmt(cost)}`\n"
            )
            if summary_part:
                msg += f"{summary_part}\n"
            msg += (
                f"━ Aujourd'hui: `{_fmt(today_total)}`\n"
                f"━ Semaine: `{_fmt(week_total)}`\n"
                f"━ Mois: `{_fmt(month_total)}`"
            )

            from bot.notifier import notify_cost
            await notify_cost(msg)
        except Exception:
            logger.exception("Erreur lors de la notification de coût")

    return cost


def _month_start() -> str:
    now = datetime.now()
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()


def _today_start() -> str:
    now = datetime.now()
    return now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()


def _week_start() -> str:
    now = datetime.now()
    monday = now - timedelta(days=now.weekday())
    return monday.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()


async def get_costs(since: str) -> list[dict]:
    return await db.query_costs(since)


async def get_monthly_total() -> float:
    rows = await get_costs(_month_start())
    return sum(r["cost_usd"] for r in rows)


def _fmt(usd: float) -> str:
    """Affiche un montant USD avec la précision adaptée."""
    if usd == 0:
        return "$0.00"
    if usd < 0.01:
        return f"${usd:.4f}"
    return f"${usd:.2f}"


async def format_costs_message(period: str = "month") -> str:
    from config import MONTHLY_BUDGET_USD

    if period == "today":
        since = _today_start()
        title = f"Coûts — Aujourd'hui ({datetime.now().strftime('%d/%m/%Y')})"
    elif period == "week":
        since = _week_start()
        title = "Coûts — 7 derniers jours"
    else:
        since = _month_start()
        now = datetime.now()
        title = f"Coûts — {now.strftime('%B %Y').capitalize()}"

    rows = await get_costs(since)
    total = sum(r["cost_usd"] for r in rows)
    count = len(rows)

    # Par agent
    by_agent: dict[str, dict] = {}
    for r in rows:
        a = r["agent"]
        if a not in by_agent:
            by_agent[a] = {"cost": 0.0, "calls_claude": 0, "calls_groq": 0}
        by_agent[a]["cost"] += r["cost_usd"]
        if r["provider"] == "claude":
            by_agent[a]["calls_claude"] += 1
        else:
            by_agent[a]["calls_groq"] += 1

    # Par projet
    by_project: dict[str, float] = {}
    for r in rows:
        p = r["project"] or "—"
        by_project[p] = by_project.get(p, 0.0) + r["cost_usd"]

    lines = [title, "━━━━━━━━━━━━━━━━━━"]

    if period == "month":
        lines.append(f"Total : {_fmt(total)} / ${MONTHLY_BUDGET_USD:.0f} budget")
    else:
        lines.append(f"Total : {_fmt(total)}  ({count} appels)")

    if by_agent:
        lines.append("\nPar agent :")
        for name, data in sorted(by_agent.items()):
            calls_info = []
            if data["calls_claude"]:
                calls_info.append(f"{data['calls_claude']} Claude")
            if data["calls_groq"]:
                calls_info.append(f"{data['calls_groq']} Groq")
            calls_str = ", ".join(calls_info) or "0 appels"
            lines.append(f"  {name:<10}: {_fmt(data['cost'])}  ({calls_str})")

    if by_project and not (len(by_project) == 1 and "—" in by_project):
        lines.append("\nPar projet :")
        for proj, cost in sorted(by_project.items(), key=lambda x: -x[1]):
            lines.append(f"  {proj:<20}: {_fmt(cost)}")

    if period == "month":
        # Tendance
        now = datetime.now()
        days_elapsed = now.day
        days_in_month = monthrange(now.year, now.month)[1]
        if days_elapsed > 0 and total > 0:
            trend = total / days_elapsed * days_in_month
            status = "dans le budget" if trend <= MONTHLY_BUDGET_USD else "dépassement prévu"
            lines.append(f"\nTendance mois : ~{_fmt(trend)} ({status})")

    return "\n".join(lines)


async def format_budget_message() -> str:
    from config import MONTHLY_BUDGET_USD

    total = await get_monthly_total()
    remaining = MONTHLY_BUDGET_USD - total
    pct = (total / MONTHLY_BUDGET_USD * 100) if MONTHLY_BUDGET_USD > 0 else 0

    bar_len = 20
    filled = int(bar_len * pct / 100)
    bar = "█" * filled + "░" * (bar_len - filled)

    emoji = "🟢" if pct < 50 else ("🟡" if pct < 80 else ("🔴" if pct >= 95 else "🟠"))

    return (
        f"Budget mensuel\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"{emoji} [{bar}] {pct:.1f}%\n"
        f"Dépensé  : {_fmt(total)}\n"
        f"Restant  : {_fmt(remaining)}\n"
        f"Budget   : ${MONTHLY_BUDGET_USD:.0f}"
    )

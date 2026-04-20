import logging
from datetime import datetime
from costs.tracker import get_monthly_total

logger = logging.getLogger(__name__)

# Seuils d'alerte en pourcentage du budget mensuel
THRESHOLDS = [
    (95, "🔴 ALERTE CRITIQUE : budget à {pct:.0f}% (${spent:.2f}/${budget:.0f}). Le Builder bascule automatiquement sur Groq."),
    (80, "🟠 Alerte budget : {pct:.0f}% utilisé (${spent:.2f}/${budget:.0f})."),
    (50, "🟡 Info budget : 50% atteint (${spent:.2f}/${budget:.0f})."),
]

# Seuils déjà notifiés ce mois : {(year, month, threshold_pct)}
_notified: set[tuple] = set()

# Flag : Builder forcé sur Groq si budget > 95%
builder_force_groq: bool = False


def set_notify_fn(fn):
    """Rétrocompatibilité — délègue au notifier centralisé."""
    from bot.notifier import set_send_fns
    set_send_fns(fn)


async def check_budget(new_cost_usd: float = 0.0):
    global builder_force_groq
    from config import MONTHLY_BUDGET_USD
    from bot import notifier

    if MONTHLY_BUDGET_USD <= 0:
        return

    spent = await get_monthly_total()
    pct = spent / MONTHLY_BUDGET_USD * 100
    now = datetime.now()
    key_base = (now.year, now.month)

    for threshold, template in THRESHOLDS:
        key = (*key_base, threshold)
        if pct >= threshold and key not in _notified:
            _notified.add(key)
            msg = template.format(pct=pct, spent=spent, budget=MONTHLY_BUDGET_USD)
            logger.warning(msg)
            await notifier.notify_cost(msg)
            if threshold >= 95:
                builder_force_groq = True
                logger.warning("Builder forcé sur Groq (budget > 95%%)")
            break  # Une seule alerte par appel

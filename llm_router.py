"""
LLM Router — Route les appels vers Claude ou Groq selon le type de tâche.
Trace chaque appel dans cost_logs et vérifie les alertes budget.

Tâches → Provider :
  admin_chat, builder_complex_code, decision_making  → Claude Sonnet
  planner, builder_simple_refacto, analysis          → Groq llama-3.3-70b
  builder_lint, builder_format, code_review          → Groq kimi-k2
  watcher_summary, quick_classification              → Groq llama-3.1-8b
"""

import logging
import asyncio
import anthropic
from config import ANTHROPIC_API_KEY, GROQ_API_KEY, CLAUDE_MODEL
from costs.tracker import log_call
from costs.alerts import check_budget

logger = logging.getLogger(__name__)

# Clients (initialisés une seule fois)
_anthropic_client: anthropic.AsyncAnthropic | None = None
_groq_client = None  # groq.AsyncGroq

TASK_ROUTING: dict[str, str] = {
    "admin_chat": "claude",
    "builder_complex_code": "claude",
    "decision_making": "claude",
    "planner": "groq_large",
    "builder_simple_refacto": "groq_large",
    "analysis": "groq_large",
    "builder_lint": "groq_code",
    "builder_format": "groq_code",
    "code_review": "groq_code",
    "watcher_summary": "groq_fast",
    "quick_classification": "groq_fast",
}

PROVIDERS: dict[str, dict] = {
    "claude": {
        "model": CLAUDE_MODEL,
        "cost": "3$/M input, 15$/M output",
    },
    "groq_large": {
        "model": "llama-3.3-70b-versatile",
        "cost": "gratuit",
    },
    "groq_code": {
        "model": "moonshotai/kimi-k2-instruct",
        "cost": "gratuit",
    },
    "groq_fast": {
        "model": "llama-3.1-8b-instant",
        "cost": "gratuit",
    },
}


def _get_anthropic() -> anthropic.AsyncAnthropic:
    global _anthropic_client
    if _anthropic_client is None:
        _anthropic_client = anthropic.AsyncAnthropic(api_key=ANTHROPIC_API_KEY)
    return _anthropic_client


def _get_groq():
    global _groq_client
    if _groq_client is None:
        try:
            from groq import AsyncGroq
            _groq_client = AsyncGroq(api_key=GROQ_API_KEY)
        except ImportError:
            logger.error("Package 'groq' non installé. pip install groq")
            raise
    return _groq_client


async def call_claude(
    messages: list[dict],
    system: str = "",
    tools: list[dict] | None = None,
    max_tokens: int = 4096,
    agent: str = "admin",
    project: str | None = None,
    request_summary: str = "",
) -> anthropic.types.Message:
    """
    Appelle l'API Claude, trace les coûts, vérifie les alertes budget.
    Retourne un objet Message Anthropic natif (compatible avec le tool-use loop).

    Prompt caching : le system prompt et les définitions d'outils sont marqués
    cache_control=ephemeral → 90% de réduction sur les tokens cachés (0.30$/M au lieu de 3$/M).
    """
    client = _get_anthropic()

    # Système avec cache_control sur le bloc statique
    system_block = None
    if system:
        system_block = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]

    # Outils avec cache_control sur le dernier (Anthropic cache tout jusqu'au dernier marqué)
    cached_tools = None
    if tools:
        cached_tools = [t.copy() for t in tools]
        cached_tools[-1] = {**cached_tools[-1], "cache_control": {"type": "ephemeral"}}

    kwargs: dict = {
        "model": CLAUDE_MODEL,
        "max_tokens": max_tokens,
        "messages": messages,
    }
    if system_block:
        kwargs["system"] = system_block
    if cached_tools:
        kwargs["tools"] = cached_tools

    response = await client.messages.create(**kwargs)

    usage = response.usage
    input_tokens = usage.input_tokens
    output_tokens = usage.output_tokens
    # Tokens servis depuis le cache (coût 0.30$/M au lieu de 3$/M)
    cache_read = getattr(usage, "cache_read_input_tokens", 0) or 0
    # Tokens écrits en cache ce tour (coût 3.75$/M, amorti sur les appels suivants)
    cache_write = getattr(usage, "cache_creation_input_tokens", 0) or 0

    if cache_read or cache_write:
        logger.debug(f"Cache — read: {cache_read}, write: {cache_write}, saved: ~{cache_read * 2.7 / 1_000_000:.4f}$")

    # Calcul du coût réel : les tokens servis depuis le cache coûtent 0.30$/M (vs 3$/M plein tarif)
    billable_input = (input_tokens - cache_read) + int(cache_read * 0.1)  # cache_read à 10% du prix
    cost = await log_call(
        agent=agent,
        provider="claude",
        model=CLAUDE_MODEL,
        input_tokens=billable_input,
        output_tokens=output_tokens,
        project=project,
        request_summary=request_summary,
    )

    # Vérification budget en arrière-plan pour ne pas bloquer la réponse
    asyncio.create_task(check_budget(cost))

    return response


async def call_groq(
    messages: list[dict],
    task_type: str = "groq_fast",
    system: str = "",
    max_tokens: int = 2048,
    agent: str = "unknown",
    project: str | None = None,
    request_summary: str = "",
) -> str:
    """
    Appelle l'API Groq (OpenAI-compatible).
    Retourne le texte de la réponse directement.
    """
    provider_key = TASK_ROUTING.get(task_type, "groq_fast")
    if not provider_key.startswith("groq"):
        provider_key = "groq_fast"

    model = PROVIDERS[provider_key]["model"]
    client = _get_groq()

    groq_messages = []
    if system:
        groq_messages.append({"role": "system", "content": system})
    groq_messages.extend(messages)

    response = await client.chat.completions.create(
        model=model,
        messages=groq_messages,
        max_tokens=max_tokens,
    )

    input_tokens = response.usage.prompt_tokens if response.usage else 0
    output_tokens = response.usage.completion_tokens if response.usage else 0

    await log_call(
        agent=agent,
        provider="groq",
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        project=project,
        request_summary=request_summary,
    )

    return response.choices[0].message.content or ""


def provider_for(task_type: str) -> str:
    """Retourne 'claude' ou 'groq' pour un type de tâche donné."""
    return "claude" if TASK_ROUTING.get(task_type, "").startswith("claude") else "groq"

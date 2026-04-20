# Agents — Système multi-agents IA pour la gestion de projets

## Résumé

Agents est un système d'agents IA spécialisés, contrôlé depuis Telegram, qui gère des projets de développement. Un Agent Admin orchestre une équipe d'agents (Planner, Builder, Watcher) avec un système de permissions dynamique et une gestion multi-projets.

Stratégie coût : **Claude pour réfléchir, Groq pour exécuter**. Budget cible : ~30-40€/mois.

---

## Architecture

### Agents

1. **Agent Admin** (point de contact unique via Telegram)
   - LLM : **Claude Sonnet** (via API Anthropic) — doit comprendre le langage naturel et prendre des décisions
   - Reçoit tous les messages de l'utilisateur
   - A tous les droits sur les autres agents : modifier leurs permissions, les activer/désactiver, changer leurs system prompts
   - Évalue les demandes des agents subordonnés via une matrice de risque
   - Tools exclusifs : `update_agent_config`, `toggle_agent`, `list_agent_logs`, `spawn_agent`

2. **Agent Planner**
   - LLM : **Groq Llama 3.3 70B** (gratuit) — découpage de tâches = pas besoin de Claude
   - Découpe les demandes en tâches techniques
   - Gère les priorités et dépendances entre tâches
   - Tools : `db_tasks`, `read_codebase`

3. **Agent Builder**
   - LLM : **Claude Sonnet** pour l'écriture de code complexe, **Groq Kimi K2** pour le lint/format/refacto simple
   - Code ET teste en une seule passe
   - Commit directement sur le repo
   - Tools : `git`, `run_tests`, `write_file`
   - Règle de routage : si la tâche est < 50 lignes de code ou est du refactoring simple → Groq. Sinon → Claude.

4. **Agent Watcher**
   - LLM : **Aucun pour les checks basiques** (commandes shell directes : `npm audit`, `git status`, linters)
   - LLM : **Groq Llama 3.1 8B** (gratuit, rapide) uniquement pour résumer les résultats en langage naturel
   - Tourne en arrière-plan (cron toutes les heures)
   - Surveille : build status, dette technique, sécurité des dépendances
   - Alerte sur Telegram seulement en cas de problème
   - Tools : `ci_status`, `lint`, `audit`

### Routage LLM (llm_router.py)

```python
# Logique de choix du modèle
PROVIDERS = {
    "claude": {
        "model": "claude-sonnet-4-6",
        "use_for": ["admin_chat", "builder_complex_code", "decision_making"],
        "cost": "3$/M input, 15$/M output"
    },
    "groq_large": {
        "model": "llama-3.3-70b-versatile",
        "use_for": ["planner", "builder_simple_refacto", "analysis"],
        "cost": "gratuit (rate limited)"
    },
    "groq_code": {
        "model": "moonshotai/kimi-k2-instruct",
        "use_for": ["builder_lint", "builder_format", "code_review"],
        "cost": "gratuit"
    },
    "groq_fast": {
        "model": "llama-3.1-8b-instant",
        "use_for": ["watcher_summary", "quick_classification"],
        "cost": "gratuit"
    }
}
```

### Optimisations de tokens

1. **Cache de contexte projet** — Le contexte du projet actif (repo, stack, rules) est envoyé UNE FOIS puis résumé. Pas renvoyé à chaque message.

2. **System prompts courts** — Max 500 tokens par system prompt. Le rôle + les rules, pas de roman.

3. **Résumés glissants** — L'historique de conversation est résumé toutes les 10 interactions au lieu d'envoyer tout l'historique. Utiliser Groq gratuit pour résumer.

4. **Watcher sans IA** — Les checks (lint, audit, git status) sont des commandes shell. L'IA n'intervient que pour résumer les résultats en une phrase.

5. **Classification avant appel** — Avant d'appeler Claude (cher), un Llama 8B gratuit classifie la complexité de la tâche. Si c'est simple → Groq. Si c'est complexe → Claude.

6. **Prompt caching Anthropic** — Utiliser le cache de prompts de l'API Anthropic pour les system prompts récurrents (90% de réduction sur les tokens cachés).

### Système de permissions

- Un **registre de permissions en DB** (SQLite pour commencer)
- Chaque agent a une config : `{ active: bool, tools: [...], file_filters: [...], system_prompt_extra: str }`
- Chaque agent **lit** sa config avant chaque action
- Seul l'Admin peut **écrire** dans le registre
- Les agents subordonnés peuvent **demander** des changements de permissions à l'Admin

### Matrice de risque (approbation dynamique)

L'Admin décide seul de valider ou de demander confirmation à l'utilisateur :

| Type de demande              | Risque  | Action de l'Admin         |
|------------------------------|---------|---------------------------|
| Installer un package npm     | Bas     | Valide seul               |
| Modifier un fichier existant | Bas     | Valide seul               |
| Créer un nouvel endpoint API | Moyen   | Demande à l'utilisateur   |
| Accès aux secrets / .env     | Haut    | Demande à l'utilisateur   |
| Supprimer des fichiers       | Haut    | Demande à l'utilisateur   |
| Déployer en production       | Haut    | Demande toujours          |

- La matrice **évolue** : si l'utilisateur dit "oui" → le risque baisse pour ce type. Si "non" → le risque monte.
- Si l'utilisateur ne répond pas dans un délai configurable (ex: 2h) → action par défaut configurable (refus par défaut).
- L'agent subordonné est **mis en pause** sur cette tâche en attendant, mais continue ses autres tâches.

### Multi-projets

- Chaque projet = une entrée en DB avec : `repo_url`, `stack`, `rules`, `permission_overrides`, `task_history`
- Commande `switch [projet]` pour changer de contexte
- Le system prompt des agents est composé dynamiquement : partie fixe (rôle) + partie variable (projet actif)
- Un seul projet actif à la fois pour commencer

### Commandes Telegram

L'Admin comprend le langage naturel, mais voici les raccourcis :
- `projets` — liste tous les projets avec leur état
- `status` — état détaillé du projet actif (que fait chaque agent)
- `recap` — résumé des dernières 24h (fait, en cours, décisions prises, en attente)
- `switch [nom]` — changer de projet actif
- `logs` — voir les actions récentes des agents
- `stop [agent]` — mettre un agent en pause
- `perms` — voir les permissions actuelles
- `coûts` — coûts du mois : total, par agent, par projet, tendance
- `coûts aujourd'hui` — détail de la journée
- `budget` — budget restant vs limite

L'Admin envoie aussi des messages proactivement :
- Résumé quotidien le soir
- Alertes immédiates du Watcher
- Demandes d'approbation avec boutons [Oui] [Non] [Oui pour cette fois]

### Mémoire (inspiré de FORGE-0)

- **SQLite** pour les données structurées (projets, tâches, permissions, logs, matrice de risque)
- **ChromaDB** pour la recherche sémantique (retrouver des décisions passées, des tâches similaires, du contexte pertinent)
- **Résumés glissants** pour la conversation Telegram (on ne garde pas tout, on résume)

### Suivi des coûts (CRITIQUE)

Chaque appel LLM est tracké dans une table SQLite `cost_logs` :

```sql
CREATE TABLE cost_logs (
    id TEXT PRIMARY KEY,
    timestamp TEXT NOT NULL,
    agent TEXT NOT NULL,          -- admin, planner, builder, watcher
    provider TEXT NOT NULL,       -- claude, groq
    model TEXT NOT NULL,          -- claude-sonnet-4-6, llama-3.3-70b, etc.
    input_tokens INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    cost_usd REAL NOT NULL,       -- coût calculé en USD
    task_id TEXT,                  -- lien vers la tâche (optionnel)
    project TEXT,                  -- projet actif au moment de l'appel
    request_summary TEXT           -- résumé court de la demande (50 chars max)
);
```

**Calcul du coût** — le `llm_router.py` calcule le coût APRÈS chaque appel :
- Claude Sonnet : input_tokens × 3 / 1_000_000 + output_tokens × 15 / 1_000_000
- Groq : 0 (gratuit)
- Les tokens sont retournés dans la réponse de chaque API (usage.input_tokens, usage.output_tokens)

**Commandes Telegram pour les coûts** :
- `coûts` ou `costs` — résumé du mois en cours : total, par agent, par projet
- `coûts aujourd'hui` — détail de la journée
- `coûts semaine` — détail de la semaine
- `budget` — affiche le budget restant vs la limite configurée

**Exemple de réponse à `coûts`** :
```
Coûts — Avril 2026
━━━━━━━━━━━━━━━━━━
Total : 18.42€ / 50€ budget

Par agent :
  Admin    : 6.20€  (142 appels)
  Builder  : 11.80€ (89 appels Claude, 234 appels Groq)
  Planner  : 0.00€  (167 appels Groq)
  Watcher  : 0.42€  (12 résumés Groq)

Par projet :
  Data Peek    : 14.30€
  Mon app      : 4.12€

Aujourd'hui : 1.23€ (23 appels)
Tendance mois : ~27€ (dans le budget)
```

**Alertes automatiques** :
- À 50% du budget mensuel → message d'info
- À 80% du budget mensuel → alerte orange
- À 95% du budget mensuel → alerte rouge + l'Admin bascule automatiquement le Builder sur Groq pour tout
- Budget configurable dans `.env` : `MONTHLY_BUDGET_USD=50`

**Ajout dans la structure du dossier** :
- `costs/tracker.py` — enregistre chaque appel, calcule les coûts, helpers de requête
- `costs/alerts.py` — vérifie les seuils et envoie les alertes Telegram

---

## Stack technique

| Composant         | Techno                                      |
|-------------------|---------------------------------------------|
| Langage           | Python 3.12+                                |
| LLM principal     | API Claude Sonnet (Admin + Builder complexe) |
| LLM secondaire    | API Groq gratuite (Planner, Watcher, tâches simples) |
| Interface         | python-telegram-bot                         |
| Base de données   | SQLite                                      |
| Recherche sémantique | ChromaDB (local, gratuit)                |
| Git               | subprocess (git CLI)                        |
| Hébergement       | Mac local (phase 1) → VPS Hetzner (phase 2) |

---

## Structure du dossier

```
agents/
├── main.py                  # Point d'entrée, lance le bot Telegram + cron Watcher
├── config.py                # Clés API, chemins, constantes
├── llm_router.py            # Routage intelligent Claude vs Groq selon la tâche
│
├── db/
│   ├── database.py          # Init SQLite, helpers
│   ├── models.py            # Schémas : projets, agents, tâches, permissions, logs, matrice
│   └── agents.db            # Fichier SQLite (généré)
│
├── memory/
│   ├── store.py             # Mémoire ChromaDB (recherche sémantique)
│   └── summarizer.py        # Résumés glissants de conversation (via Groq gratuit)
│
├── agents/
│   ├── base.py              # Classe de base Agent (lecture permissions, appel LLM via router)
│   ├── admin.py             # Agent Admin (orchestrateur, gestion permissions)
│   ├── planner.py           # Agent Planner (découpage tâches)
│   ├── builder.py           # Agent Builder (code + tests, routage Claude/Groq)
│   └── watcher.py           # Agent Watcher (shell + résumé Groq)
│
├── tools/
│   ├── git_tools.py         # commit, branch, push, diff
│   ├── file_tools.py        # Lecture/écriture fichiers projet
│   ├── test_tools.py        # Lancer des tests
│   └── shell_tools.py       # npm audit, linters, commandes système
│
├── costs/
│   ├── tracker.py           # Log chaque appel LLM, calcul coût, requêtes agrégées
│   └── alerts.py            # Seuils budget, alertes Telegram automatiques
│
├── telegram/
│   ├── bot.py               # Setup bot Telegram
│   └── handlers.py          # Handlers messages + callbacks boutons
│
├── prompts/
│   ├── admin.md             # System prompt Admin (~500 tokens max)
│   ├── planner.md           # System prompt Planner
│   ├── builder.md           # System prompt Builder
│   └── watcher.md           # System prompt Watcher
│
├── .env                     # ANTHROPIC_API_KEY, GROQ_API_KEY, TELEGRAM_BOT_TOKEN, MONTHLY_BUDGET_USD
├── requirements.txt         # Dépendances Python
└── README.md
```

---

## Budget estimé (stratégie mixte)

| Poste                        | Coût estimé   |
|------------------------------|---------------|
| Claude Sonnet (Admin + Builder) | ~20-30€/mois |
| Groq (Planner + Watcher + résumés) | 0€ (gratuit) |
| ChromaDB                     | 0€ (local)    |
| Hébergement                  | 0€ (Mac) puis ~5€/mois (VPS) |
| **Total**                    | **~25-35€/mois** |

---

## Phases de développement

### Phase 1 : Base fonctionnelle
1. `config.py` + `.env` + `requirements.txt`
2. `llm_router.py` — routage Claude / Groq
3. `costs/tracker.py` — tracking de chaque appel LLM (intégré dans llm_router)
4. `db/` — SQLite avec schémas projets, agents, permissions, cost_logs
5. `telegram/bot.py` — bot Telegram basique qui reçoit des messages
6. `agents/admin.py` — Agent Admin qui comprend le langage naturel et répond
7. Test : tu envoies "salut" sur Telegram, l'Admin répond. Tu tapes "coûts", tu vois le coût de l'appel.

### Phase 2 : Planner + Builder
7. `agents/planner.py` — découpe les demandes en tâches (Groq)
8. `agents/builder.py` — code et commit (Claude pour le complexe, Groq pour le simple)
9. `tools/git_tools.py` + `tools/file_tools.py`
10. Test : tu dis "ajoute un bouton dark mode à Data Peek", le Planner crée les tâches, le Builder code

### Phase 3 : Permissions + Watcher
11. Registre de permissions + matrice de risque
12. `agents/watcher.py` — cron de surveillance (shell + Groq)
13. Système d'approbation avec boutons Telegram
14. Test : le Builder demande accès à .env, l'Admin te demande

### Phase 4 : Multi-projets + Mémoire
15. `memory/` — ChromaDB + résumés glissants
16. Multi-projets avec `switch`
17. Résumé quotidien automatique

---

## Notes pour Claude Code

- **Commencer par la Phase 1** : on veut un bot Telegram + Admin qui fonctionne avant d'ajouter quoi que ce soit
- **Le cost tracker est dans la Phase 1** — chaque appel LLM doit être tracké dès le premier jour. Le `llm_router.py` appelle `tracker.log()` après chaque réponse API.
- Utiliser `python-telegram-bot` v21+ (async)
- Pour Groq : `groq` package Python, même interface que OpenAI
- Pour Claude : `anthropic` package Python, utiliser le tool use pour les outils des agents
- Chaque agent lit ses permissions depuis la DB AVANT chaque action
- Les system prompts sont dans `/prompts/*.md`, courts (500 tokens max)
- Le `llm_router.py` est central : il décide quel LLM appeler selon le type de tâche
- Utiliser le prompt caching d'Anthropic pour les system prompts récurrents (90% de réduction sur les tokens cachés)
- Le Watcher utilise `subprocess.run()` pour les commandes shell, pas d'IA pour ça
- Les résumés de conversation passent par Groq (gratuit) pas Claude
- Le cost tracker log : agent, provider, model, input/output tokens, coût USD, projet actif
- Les alertes budget (50%, 80%, 95%) sont vérifiées après chaque appel Claude (pas Groq, c'est gratuit)
- À 95% du budget, le système bascule AUTOMATIQUEMENT le Builder sur Groq uniquement
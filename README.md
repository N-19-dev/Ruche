# Agents — Système multi-agents IA via Telegram

Système d'agents IA spécialisés contrôlé depuis Telegram. Un Agent Admin (Claude Sonnet) orchestre des agents subordonnés (Planner, Builder, Watcher) avec tracking des coûts en temps réel.

---

## Ce qui est implémenté

### Phase 1 — Terminée ✅

| Module | Fichier | Détail |
|--------|---------|--------|
| Point d'entrée | `main.py` | Lance le bot Telegram + câble le cost bot secondaire |
| Config | `config.py` | Charge `.env`, expose toutes les constantes |
| Routeur LLM | `llm_router.py` | Choisit Claude vs Groq selon la tâche, log chaque appel |
| Base de données | `database/db.py` | SQLite async (`ruche.db`) — projets, agents, tâches, permissions, cost_logs |
| Bot Telegram | `bot/telegram_bot.py` | Setup PTB v21 async, application principale |
| Handlers | `bot/handlers.py` | Reçoit les messages, gère les callbacks boutons, historique persistant SQLite |
| Notifier | `bot/notifier.py` | `notify_text`, `notify_approval`, `notify_cost`, `notify_photo` |
| Agent Admin | `agents/admin.py` | Boucle agentique Claude avec tool use, callbacks live, step counter, breadcrumb trail |
| Cost tracker | `costs/tracker.py` | Log chaque appel LLM, calcule coût USD, requêtes agrégées jour/semaine/mois |
| Cost alerts | `costs/alerts.py` | Seuils 50%/80%/95% du budget, bascule Builder sur Groq à 95% |
| Mémoire | `memory/store.py` | ChromaDB local pour recherche sémantique |
| Résumés | `memory/summarizer.py` | Résumés glissants de conversation via Groq (gratuit) |

### Phase 2 — Fichiers créés, intégration à finaliser 🔄

| Module | Fichier | Détail |
|--------|---------|--------|
| Agent Planner | `agents/planner.py` | Découpe en tâches (Groq Llama 3.3 70B) |
| Agent Builder | `agents/builder.py` | Code + commit (Claude pour complexe, Groq pour simple) |
| Agent Watcher | `agents/watcher.py` | Shell + résumé Groq, pas encore câblé en cron |

### Outils (tous disponibles pour l'Admin) ✅

| Outil | Fichier | Capacités |
|-------|---------|-----------|
| Git | `tools/git_tools.py` | commit, branch, push, diff, status |
| Fichiers | `tools/file_tools.py` | Lecture/écriture dans les repos des projets |
| Tests | `tools/test_tools.py` | Lance les suites de tests |
| Shell | `tools/shell_tools.py` | npm audit, linters, commandes système |
| Browser | `tools/browser_tools.py` | Playwright headless persistant — navigate, click, screenshot → envoie la photo sur Telegram |
| GitHub | `tools/github_tools.py` | PR, issues, repos via PyGithub |
| Notion | `tools/notion_tools.py` | Lecture/écriture base de données Notion projets |
| Review | `tools/review_tools.py` | Code review automatisé |
| Discovery | `tools/discovery.py` | Exploration de codebase |

---

## Architecture de coût

**Stratégie : Claude pour réfléchir, Groq pour exécuter.**

```
Admin chat / décisions    → Claude Sonnet 4.6  (~3$/M input, 15$/M output)
Builder code complexe     → Claude Sonnet 4.6
Planner / tâches simples  → Groq Llama 3.3 70B (gratuit)
Builder lint/format       → Groq Kimi K2       (gratuit)
Watcher résumés           → Groq Llama 3.1 8B  (gratuit)
```

Chaque appel est loggé dans `cost_logs` (SQLite). Commandes Telegram : `coûts`, `coûts aujourd'hui`, `coûts semaine`, `budget`.

Deux bots Telegram :
- **Bot principal** (`TELEGRAM_BOT_TOKEN`) — interface utilisateur
- **Bot coûts** (`TELEGRAM_COST_BOT_TOKEN`) — notifications de coût en temps réel dans un chat dédié

---

## Variables d'environnement

Copier `.env.example` → `.env` et remplir :

```env
# Bot principal
TELEGRAM_BOT_TOKEN=...
TELEGRAM_ALLOWED_USER_ID=...   # ton user ID Telegram (sécurité)

# Bot coûts (bot séparé, chat séparé)
TELEGRAM_COST_BOT_TOKEN=...
TELEGRAM_COST_CHAT_ID=...

# LLMs
ANTHROPIC_API_KEY=...
GROQ_API_KEY=...

# Intégrations optionnelles
GITHUB_TOKEN=...
NOTION_API_KEY=...
NOTION_PROJECTS_DB_ID=7bb484ba3e1c459fbf89d4bf039e5a83

# Config
DB_PATH=ruche.db
APPROVAL_TIMEOUT_HOURS=2
LOG_LEVEL=INFO
MONTHLY_BUDGET_USD=25
```

---

## Lancer le projet

### 1. Prérequis

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium   # pour les browser tools
```

### 2. Configurer `.env`

```bash
cp .env.example .env
# éditer .env avec tes clés
```

### 3. Lancer

```bash
source .venv/bin/activate
python main.py
```

La DB SQLite (`ruche.db`) est créée automatiquement au premier lancement.

---

## Commandes Telegram

| Commande | Description |
|----------|-------------|
| *(message libre)* | L'Admin comprend le langage naturel |
| `status` | État du projet actif |
| `recap` | Résumé des dernières 24h |
| `projets` | Liste tous les projets |
| `switch [nom]` | Changer de projet actif |
| `logs` | Actions récentes des agents |
| `stop [agent]` | Mettre un agent en pause |
| `perms` | Permissions actuelles |
| `coûts` | Total du mois par agent/projet |
| `coûts aujourd'hui` | Détail de la journée |
| `coûts semaine` | Détail de la semaine |
| `budget` | Budget restant vs limite |

---

## Structure des fichiers

```
agents/
├── main.py                  # Point d'entrée
├── config.py                # Variables d'environnement
├── llm_router.py            # Routage Claude / Groq
├── ruche.db                 # SQLite (généré)
├── chroma_store/            # ChromaDB (généré)
│
├── agents/
│   ├── admin.py             # ✅ Agent Admin — boucle agentique complète
│   ├── planner.py           # 🔄 Agent Planner — à intégrer
│   ├── builder.py           # 🔄 Agent Builder — à intégrer
│   └── watcher.py           # 🔄 Agent Watcher — à intégrer en cron
│
├── bot/
│   ├── telegram_bot.py      # Setup PTB
│   ├── handlers.py          # Handlers messages + historique SQLite
│   └── notifier.py          # notify_text / notify_photo / notify_cost
│
├── costs/
│   ├── tracker.py           # Log appels LLM, calcul USD
│   └── alerts.py            # Alertes budget automatiques
│
├── database/
│   └── db.py                # Init SQLite + helpers async
│
├── memory/
│   ├── store.py             # ChromaDB recherche sémantique
│   └── summarizer.py        # Résumés glissants via Groq
│
├── tools/                   # Tous câblés dans admin.py
│   ├── browser_tools.py     # Playwright headless + screenshot Telegram
│   ├── git_tools.py
│   ├── file_tools.py
│   ├── github_tools.py
│   ├── notion_tools.py
│   ├── review_tools.py
│   ├── shell_tools.py
│   └── test_tools.py
│
├── prompts/                 # System prompts courts (≤500 tokens)
│   ├── admin.md
│   ├── builder.md
│   ├── planner.md
│   └── watcher.md
│
├── .env                     # Secrets (gitignored)
├── .env.example             # Template
└── requirements.txt
```

---

## Prochaines étapes (Phase 2 & 3)

- [ ] Câbler `planner.py` + `builder.py` dans la boucle de l'Admin
- [ ] Relancer le Watcher en cron (APScheduler dans `main.py`)
- [ ] Système de permissions complet + matrice de risque dynamique
- [ ] Boutons Telegram [Oui] [Non] [Oui pour cette fois] pour les approbations
- [ ] Multi-projets avec commande `switch`
- [ ] Résumé quotidien automatique le soir

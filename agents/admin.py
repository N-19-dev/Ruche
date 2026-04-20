import json
import logging
from pathlib import Path
from database import db
import llm_router
from agents.planner import run_planner
from tools import git_tools, file_tools, shell_tools, browser_tools
from agents.builder import run_builder
from bot import notifier
from memory import store as memory_store

logger = logging.getLogger(__name__)

# --- Tool definitions for Claude API ---

ADMIN_TOOLS = [
    {
        "name": "get_projects",
        "description": "Liste tous les projets avec leur état.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "get_project_status",
        "description": "Retourne l'état détaillé du projet actif.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "switch_project",
        "description": "Change le projet actif.",
        "input_schema": {
            "type": "object",
            "properties": {"project_name": {"type": "string", "description": "Nom du projet"}},
            "required": ["project_name"],
        },
    },
    {
        "name": "create_project",
        "description": "Crée un nouveau projet.",
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "description": {"type": "string"},
                "repo_path": {"type": "string"},
            },
            "required": ["name"],
        },
    },
    {
        "name": "get_agents",
        "description": "Retourne l'état de tous les agents (actif/inactif, permissions).",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "pause_agent",
        "description": "Met un agent en pause ou le réactive.",
        "input_schema": {
            "type": "object",
            "properties": {
                "agent_name": {"type": "string", "enum": ["planner", "builder", "watcher"]},
                "active": {"type": "boolean"},
            },
            "required": ["agent_name", "active"],
        },
    },
    {
        "name": "update_agent_permissions",
        "description": "Modifie les permissions (outils autorisés) d'un agent.",
        "input_schema": {
            "type": "object",
            "properties": {
                "agent_name": {"type": "string"},
                "allowed_tools": {"type": "array", "items": {"type": "string"}},
                "system_prompt_extra": {"type": "string"},
            },
            "required": ["agent_name"],
        },
    },
    {
        "name": "get_permissions",
        "description": "Affiche les permissions actuelles de tous les agents.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "get_recent_actions",
        "description": "Retourne les actions récentes des agents.",
        "input_schema": {
            "type": "object",
            "properties": {"hours": {"type": "integer", "default": 24}},
            "required": [],
        },
    },
    {
        "name": "get_risk_matrix",
        "description": "Affiche la matrice de risque complète.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "evaluate_and_approve",
        "description": "Évalue le risque d'une action et décide si l'approbation utilisateur est requise. Retourne approved=True si auto-approuvé, ou crée une demande d'approbation.",
        "input_schema": {
            "type": "object",
            "properties": {
                "agent_name": {"type": "string"},
                "action_type": {"type": "string"},
                "description": {"type": "string"},
            },
            "required": ["agent_name", "action_type", "description"],
        },
    },
    {
        "name": "get_pending_approvals",
        "description": "Liste les approbations en attente.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "dispatch_to_planner",
        "description": "Envoie une demande de développement au Planner qui la décompose en tâches atomiques.",
        "input_schema": {
            "type": "object",
            "properties": {
                "request": {"type": "string", "description": "La demande à décomposer en tâches"}
            },
            "required": ["request"],
        },
    },
    {
        "name": "get_tasks",
        "description": "Liste les tâches du projet actif, avec filtre optionnel par statut.",
        "input_schema": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["pending", "in_progress", "done", "failed"],
                    "description": "Filtre par statut (optionnel)"
                }
            },
            "required": [],
        },
    },
    {
        "name": "execute_task",
        "description": "Demande au Builder d'exécuter une tâche spécifique par son ID.",
        "input_schema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "integer", "description": "ID de la tâche à exécuter"}
            },
            "required": ["task_id"],
        },
    },
    {
        "name": "find_and_register_project",
        "description": (
            "Recherche un dossier projet sur le Mac par son nom et l'enregistre automatiquement. "
            "Si plusieurs résultats, présente les candidats à l'utilisateur."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "folder_name": {"type": "string", "description": "Nom du dossier à rechercher"},
                "description": {"type": "string", "description": "Description du projet (optionnel)"},
            },
            "required": ["folder_name"],
        },
    },
    {
        "name": "list_prs",
        "description": "Liste les pull requests ouvertes du projet actif sur GitHub.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "review_pr",
        "description": (
            "Analyse une PR GitHub et génère une revue de code détaillée. "
            "Peut poster la revue directement comme commentaire GitHub."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "pr_number": {"type": "integer", "description": "Numéro de la PR"},
                "post_comment": {
                    "type": "boolean",
                    "description": "Poster la revue sur GitHub (défaut: true)",
                },
            },
            "required": ["pr_number"],
        },
    },
    {
        "name": "post_pr_comment",
        "description": "Poste un commentaire sur une PR GitHub.",
        "input_schema": {
            "type": "object",
            "properties": {
                "pr_number": {"type": "integer"},
                "comment": {"type": "string"},
            },
            "required": ["pr_number", "comment"],
        },
    },
    {
        "name": "send_approval_request",
        "description": (
            "Envoie une demande d'approbation à l'utilisateur via Telegram avec les boutons "
            "[Oui] [Non] [Oui pour cette fois]. À appeler uniquement après avoir évalué "
            "qu'une action nécessite une confirmation humaine."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "approval_id": {"type": "integer", "description": "ID de l'approbation créée par evaluate_and_approve"},
                "message": {"type": "string", "description": "Message explicatif pour l'utilisateur (ce qui est demandé et pourquoi)"},
            },
            "required": ["approval_id", "message"],
        },
    },
    {
        "name": "git_status",
        "description": "Affiche les fichiers modifiés/non-commités du projet actif (git status --short).",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "git_branch",
        "description": "Retourne la branche courante du projet actif.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "git_log",
        "description": "Affiche les derniers commits du projet actif.",
        "input_schema": {
            "type": "object",
            "properties": {"n": {"type": "integer", "description": "Nombre de commits (défaut: 10)", "default": 10}},
            "required": [],
        },
    },
    {
        "name": "git_diff",
        "description": "Affiche le diff des modifications non-commitées du projet actif.",
        "input_schema": {
            "type": "object",
            "properties": {"staged": {"type": "boolean", "description": "Diff des fichiers stagés uniquement", "default": False}},
            "required": [],
        },
    },
    {
        "name": "read_file",
        "description": "Lit le contenu d un fichier dans le repo du projet actif.",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Chemin relatif au repo (ex: src/index.js)"}},
            "required": ["path"],
        },
    },
    {
        "name": "list_files",
        "description": "Liste tous les fichiers d un répertoire du projet actif.",
        "input_schema": {
            "type": "object",
            "properties": {"directory": {"type": "string", "description": "Répertoire relatif au repo (défaut: racine)", "default": "."}},
            "required": [],
        },
    },
    {
        "name": "run_shell",
        "description": (
            "Exécute une commande shell dans le répertoire du projet actif. "
            "Utilise cet outil pour toute commande git, npm, python, tests, etc. "
            "Commandes autorisées : git, npm, npx, node, python, python3, pip, pytest, ruff, make, cargo, go."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "cmd": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Commande sous forme de liste (ex: ['git', 'branch', '--show-current'])",
                },
            },
            "required": ["cmd"],
        },
    },
    {
        "name": "browser_navigate",
        "description": "Ouvre une URL dans le navigateur headless. Utilise cet outil pour tester une page web, vérifier le rendu, ou commencer une séquence de test.",
        "input_schema": {
            "type": "object",
            "properties": {"url": {"type": "string", "description": "URL complète (ex: http://localhost:5173 ou https://staging.monapp.com)"}},
            "required": ["url"],
        },
    },
    {
        "name": "browser_screenshot",
        "description": "Prend un screenshot de la page courante et l'envoie à l'utilisateur sur Telegram. Utilise après navigate ou click pour vérifier le résultat visuellement.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "browser_click",
        "description": "Clique sur un élément de la page. Accepte un sélecteur CSS (ex: '#submit-btn', '.nav-link') ou un texte visible (ex: 'Connexion', 'Valider').",
        "input_schema": {
            "type": "object",
            "properties": {"selector": {"type": "string", "description": "Sélecteur CSS ou texte visible du bouton/lien"}},
            "required": ["selector"],
        },
    },
    {
        "name": "browser_fill",
        "description": "Remplit un champ de formulaire (input, textarea). Utilise un sélecteur CSS.",
        "input_schema": {
            "type": "object",
            "properties": {
                "selector": {"type": "string", "description": "Sélecteur CSS du champ (ex: '#email', 'input[name=password]')"},
                "value": {"type": "string", "description": "Valeur à saisir"},
            },
            "required": ["selector", "value"],
        },
    },
    {
        "name": "browser_get_text",
        "description": "Récupère le texte visible d'un élément ou de toute la page. Utile pour vérifier le contenu, les messages d'erreur, ou les données affichées.",
        "input_schema": {
            "type": "object",
            "properties": {"selector": {"type": "string", "description": "Sélecteur CSS (défaut: 'body' = toute la page)", "default": "body"}},
            "required": [],
        },
    },
    {
        "name": "browser_run_js",
        "description": "Exécute du JavaScript dans la page. Utile pour lire l'état de l'app, déclencher des événements, ou inspecter le DOM.",
        "input_schema": {
            "type": "object",
            "properties": {"script": {"type": "string", "description": "Code JavaScript à exécuter (ex: 'document.title', 'window.localStorage.getItem(\"token\")')"}},
            "required": ["script"],
        },
    },
    {
        "name": "browser_close",
        "description": "Ferme le navigateur et réinitialise l'état. Utilise entre deux sessions de test indépendantes.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "notion_write",
        "description": (
            "Écrit une note dans la page Notion du projet actif. "
            "Utilise cet outil quand l'utilisateur dit 'note :', 'retiens que', 'écris dans Notion', "
            "ou quand une décision technique importante est prise et doit être documentée."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "note": {"type": "string", "description": "Contenu de la note à écrire"},
                "section": {"type": "string", "description": "Titre de la section, ex: 'Décision technique', 'Note', 'Architecture'", "default": "Note"},
            },
            "required": ["note"],
        },
    },
]


# --- Tool handlers ---

async def handle_tool_call(tool_name: str, tool_input: dict) -> str:
    try:
        if tool_name == "get_projects":
            projects = await db.get_all_projects()
            if not projects:
                return "Aucun projet."
            lines = []
            for p in projects:
                marker = "🟢" if p["is_active"] else "⚪"
                lines.append(f"{marker} **{p['name']}** — {p['status']} — {p['description'] or 'sans description'}")
            return "\n".join(lines)

        elif tool_name == "get_project_status":
            project = await db.get_active_project()
            if not project:
                return "Aucun projet actif."
            agents = await db.get_all_agents()
            actions = await db.get_recent_actions(24)
            agent_summary = "\n".join(
                f"  - {a['name']}: {'✅ actif' if a['active'] else '⏸ en pause'}"
                for a in agents if a["name"] != "admin"
            )
            recent = "\n".join(
                f"  - [{a['agent_name']}] {a['action_type']}: {a['description']}"
                for a in actions[:5]
            ) or "  Aucune action récente."
            return (
                f"**Projet actif : {project['name']}**\n"
                f"Description : {project['description'] or 'N/A'}\n"
                f"Repo : {project['repo_path'] or 'N/A'}\n\n"
                f"**Agents :**\n{agent_summary}\n\n"
                f"**Dernières actions :**\n{recent}"
            )

        elif tool_name == "switch_project":
            name = tool_input["project_name"]
            ok = await db.switch_project(name)
            if ok:
                await db.log_action("admin", "switch_project", f"Basculé vers le projet '{name}'")
                return f"✅ Projet actif changé vers **{name}**."
            return f"❌ Projet '{name}' introuvable."

        elif tool_name == "create_project":
            project = await db.create_project(
                name=tool_input["name"],
                description=tool_input.get("description", ""),
                repo_path=tool_input.get("repo_path", ""),
            )
            await db.log_action("admin", "create_project", f"Projet '{project['name']}' créé")
            return f"✅ Projet **{project['name']}** créé (id={project['id']})."

        elif tool_name == "get_agents":
            agents = await db.get_all_agents()
            lines = []
            for a in agents:
                status = "✅ actif" if a["active"] else "⏸ en pause"
                tools = ", ".join(a["allowed_tools"]) or "aucun"
                lines.append(f"**{a['name']}** — {status}\n  Outils : {tools}")
            return "\n\n".join(lines)

        elif tool_name == "pause_agent":
            name = tool_input["agent_name"]
            active = tool_input["active"]
            await db.update_agent(name, active=1 if active else 0)
            action = "réactivé" if active else "mis en pause"
            await db.log_action("admin", "pause_agent", f"Agent {name} {action}")
            return f"{'✅' if active else '⏸'} Agent **{name}** {action}."

        elif tool_name == "update_agent_permissions":
            name = tool_input["agent_name"]
            updates = {}
            if "allowed_tools" in tool_input:
                updates["allowed_tools"] = tool_input["allowed_tools"]
            if "system_prompt_extra" in tool_input:
                updates["system_prompt_extra"] = tool_input["system_prompt_extra"]
            await db.update_agent(name, **updates)
            await db.log_action("admin", "update_permissions", f"Permissions de {name} mises à jour")
            return f"✅ Permissions de **{name}** mises à jour."

        elif tool_name == "get_permissions":
            agents = await db.get_all_agents()
            lines = []
            for a in agents:
                tools = ", ".join(a["allowed_tools"]) or "aucun"
                status = "✅" if a["active"] else "⏸"
                lines.append(f"{status} **{a['name']}** : {tools}")
            return "\n".join(lines)

        elif tool_name == "get_recent_actions":
            hours = tool_input.get("hours", 24)
            actions = await db.get_recent_actions(hours)
            if not actions:
                return f"Aucune action dans les dernières {hours}h."
            lines = [
                f"[{a['created_at'][:16]}] **{a['agent_name']}** — {a['action_type']}: {a['description']} ({a['status']})"
                for a in actions
            ]
            return "\n".join(lines)

        elif tool_name == "get_risk_matrix":
            risks = await db.get_all_risks()
            lines = []
            for r in risks:
                approval = "demande user" if r["requires_user_approval"] else "auto-approuvé"
                lines.append(f"**{r['action_type']}** — {r['risk_level']} — {approval}")
            return "\n".join(lines)

        elif tool_name == "evaluate_and_approve":
            agent_name = tool_input["agent_name"]
            action_type = tool_input["action_type"]
            description = tool_input["description"]

            risk = await db.get_risk(action_type)
            if not risk:
                # Unknown action type — treat as medium risk
                await db.log_action(agent_name, action_type, description, "pending")
                approval_id = await db.create_pending_approval(agent_name, action_type, description)
                return json.dumps({
                    "approved": False,
                    "approval_id": approval_id,
                    "reason": f"Type d'action inconnu '{action_type}', approbation requise par précaution.",
                })

            if not risk["requires_user_approval"]:
                await db.log_action(agent_name, action_type, description, "auto-approved")
                return json.dumps({"approved": True, "reason": f"Risque bas ({risk['risk_level']}), auto-approuvé."})

            approval_id = await db.create_pending_approval(agent_name, action_type, description)
            await db.log_action(agent_name, action_type, description, "pending_approval")

            return json.dumps({
                "approved": False,
                "approval_id": approval_id,
                "reason": f"Risque {risk['risk_level']}, approbation utilisateur requise.",
            })

        elif tool_name == "get_pending_approvals":
            approvals = await db.get_pending_approvals()
            if not approvals:
                return "Aucune approbation en attente."
            lines = [
                f"[#{a['id']}] **{a['agent_name']}** demande : {a['action_type']} — {a['description']}"
                for a in approvals
            ]
            return "\n".join(lines)

        elif tool_name == "dispatch_to_planner":
            request = tool_input["request"]
            project = await db.get_active_project()
            tasks = await run_planner(request, project)
            if not tasks:
                return "⚠️ Le Planner n'a pas pu créer de tâches."
            lines = [
                f"#{t['id']} [{t['complexity']}] P{t['priority']} — {t['title']}"
                for t in tasks
            ]
            return f"✅ {len(tasks)} tâche(s) créée(s) :\n" + "\n".join(lines)

        elif tool_name == "get_tasks":
            project = await db.get_active_project()
            status_filter = tool_input.get("status")
            tasks = await db.get_tasks(
                status=status_filter,
                project=project["name"] if project else None,
            )
            if not tasks:
                msg = f"Aucune tâche"
                if status_filter:
                    msg += f" avec le statut '{status_filter}'"
                return msg + "."
            status_icons = {"pending": "⏳", "in_progress": "🔄", "done": "✅", "failed": "❌"}
            lines = [
                f"{status_icons.get(t['status'], '?')} #{t['id']} [{t['complexity']}] {t['title']} — {t['status']}"
                for t in tasks
            ]
            return "\n".join(lines)

        elif tool_name == "execute_task":
            task_id = tool_input["task_id"]
            project = await db.get_active_project()
            result = await run_builder(task_id, project)
            # Stocke la tâche terminée en mémoire sémantique
            task = await db.get_task(task_id)
            if task and task.get("status") == "done":
                memory_store.store_task(
                    task_id=str(task_id),
                    title=task["title"],
                    description=task["description"],
                    result=result,
                    project=(project or {}).get("name"),
                )
            return result

        elif tool_name == "git_status":
            project = await db.get_active_project()
            if not project or not project.get("repo_path"):
                return "❌ Aucun projet actif avec un repo local."
            return git_tools.git_status(project["repo_path"])

        elif tool_name == "git_branch":
            project = await db.get_active_project()
            if not project or not project.get("repo_path"):
                return "❌ Aucun projet actif avec un repo local."
            return git_tools.git_branch(project["repo_path"])

        elif tool_name == "git_log":
            project = await db.get_active_project()
            if not project or not project.get("repo_path"):
                return "❌ Aucun projet actif avec un repo local."
            return git_tools.git_log(project["repo_path"], n=tool_input.get("n", 10))

        elif tool_name == "git_diff":
            project = await db.get_active_project()
            if not project or not project.get("repo_path"):
                return "❌ Aucun projet actif avec un repo local."
            return git_tools.git_diff(project["repo_path"], staged=tool_input.get("staged", False))

        elif tool_name == "read_file":
            project = await db.get_active_project()
            repo_path = (project or {}).get("repo_path", "")
            return file_tools.read_file(tool_input["path"], repo_path)

        elif tool_name == "list_files":
            project = await db.get_active_project()
            repo_path = (project or {}).get("repo_path", "")
            return file_tools.list_files(tool_input.get("directory", "."), repo_path)

        elif tool_name == "run_shell":
            project = await db.get_active_project()
            cwd = (project or {}).get("repo_path") or "."
            cmd = tool_input["cmd"]
            return shell_tools.run_command(cmd, cwd)

        elif tool_name == "find_and_register_project":
            from tools.discovery import find_project
            folder_name = tool_input["folder_name"]
            description = tool_input.get("description", "")
            candidates = find_project(folder_name)

            if not candidates:
                return f"❌ Dossier '{folder_name}' introuvable sur ce Mac."

            if len(candidates) == 1:
                c = candidates[0]
                if not c["is_git"]:
                    return (
                        f"⚠️ Dossier trouvé : {c['path']}\n"
                        f"Stack : {c['stack']}\n"
                        f"Mais ce n'est pas un repo git. Veux-tu l'enregistrer quand même ?"
                    )
                project = await db.create_project(
                    name=folder_name,
                    description=description or f"Projet {c['stack']}",
                    repo_path=c["path"],
                )
                await db.switch_project(folder_name)
                await db.log_action("admin", "register_project", f"Projet '{folder_name}' trouvé et enregistré")
                return (
                    f"✅ Projet enregistré et activé !\n"
                    f"Nom : {folder_name}\n"
                    f"Chemin : {c['path']}\n"
                    f"Stack : {c['stack']}\n"
                    f"Git : {'oui' if c['is_git'] else 'non'}"
                )

            # Plusieurs candidats
            lines = [f"Plusieurs dossiers '{folder_name}' trouvés :"]
            for i, c in enumerate(candidates[:5], 1):
                git_label = "git ✅" if c["is_git"] else "pas git"
                lines.append(f"{i}. {c['path']} ({c['stack']}, {git_label})")
            lines.append("\nPrécise le chemin complet ou le dossier parent.")
            return "\n".join(lines)

        elif tool_name == "list_prs":
            from tools.github_tools import list_open_prs
            project = await db.get_active_project()
            if not project or not project.get("repo_path"):
                return "❌ Aucun projet actif avec un repo local."
            prs = list_open_prs(project["repo_path"])
            if not prs:
                return "Aucune PR ouverte."
            lines = []
            for pr in prs:
                draft = " [DRAFT]" if pr["draft"] else ""
                lines.append(
                    f"#{pr['number']}{draft} **{pr['title']}** — {pr['author']}\n"
                    f"  `{pr['head']}` → `{pr['base']}` | +{pr['additions']}/-{pr['deletions']} | {pr['url']}"
                )
            return "\n\n".join(lines)

        elif tool_name == "review_pr":
            from tools.github_tools import get_pr_for_review, post_pr_comment
            project = await db.get_active_project()
            if not project or not project.get("repo_path"):
                return "❌ Aucun projet actif avec un repo local."

            pr_number = tool_input["pr_number"]
            should_post = tool_input.get("post_comment", True)

            pr = get_pr_for_review(project["repo_path"], pr_number)

            review_prompt = (
                f"Fais une revue de code de cette Pull Request.\n\n"
                f"**PR #{pr['number']} : {pr['title']}**\n"
                f"Auteur : {pr['author']} | `{pr['head']}` → `{pr['base']}`\n"
                f"Description : {pr['body']}\n"
                f"Changements : {pr['changed_files']} fichiers, +{pr['additions']}/-{pr['deletions']}\n\n"
                f"## Diff\n{pr['diff']}\n\n"
            )
            if pr["existing_comments"]:
                review_prompt += "## Commentaires existants\n" + "\n\n".join(pr["existing_comments"]) + "\n\n"
            review_prompt += (
                "Fournis une revue structurée :\n"
                "1. **Résumé** des changements\n"
                "2. **Points positifs**\n"
                "3. **Problèmes** (bugs potentiels, sécurité, perf)\n"
                "4. **Suggestions** d'amélioration\n"
                "5. **Verdict** : Approve / Request changes / Neutral\n\n"
                "Sois précis et actionnable."
            )

            review_response = await llm_router.call_claude(
                messages=[{"role": "user", "content": review_prompt}],
                system="Tu es un expert en revue de code. Sois précis, concis et constructif.",
                max_tokens=2048,
                agent="admin",
                project=project.get("name"),
                request_summary=f"review PR #{pr_number}",
            )
            review_text = next(
                (b.text for b in review_response.content if hasattr(b, "text")), ""
            )

            await db.log_action("admin", "review_pr", f"Review PR #{pr_number} : {pr['title']}")

            if should_post and review_text:
                post_result = post_pr_comment(project["repo_path"], pr_number, review_text)
                return f"{review_text}\n\n---\n{post_result}"

            return review_text

        elif tool_name == "post_pr_comment":
            from tools.github_tools import post_pr_comment
            project = await db.get_active_project()
            if not project or not project.get("repo_path"):
                return "❌ Aucun projet actif."
            return post_pr_comment(
                project["repo_path"],
                tool_input["pr_number"],
                tool_input["comment"],
            )

        elif tool_name == "send_approval_request":
            approval_id = tool_input["approval_id"]
            message = tool_input["message"]
            await notifier.notify_approval(approval_id, message)
            await db.log_action("admin", "send_approval", f"Demande #{approval_id} envoyée à l'utilisateur")
            return f"✅ Demande d'approbation #{approval_id} envoyée."

        elif tool_name == "browser_navigate":
            return await browser_tools.browser_navigate(tool_input["url"])

        elif tool_name == "browser_screenshot":
            desc, path = await browser_tools.browser_screenshot()
            if path:
                await notifier.notify_photo(path, desc)
                return f"{desc}\n📤 Screenshot envoyé sur Telegram."
            return desc

        elif tool_name == "browser_click":
            return await browser_tools.browser_click(tool_input["selector"])

        elif tool_name == "browser_fill":
            return await browser_tools.browser_fill(tool_input["selector"], tool_input["value"])

        elif tool_name == "browser_get_text":
            selector = tool_input.get("selector", "body")
            return await browser_tools.browser_get_text(selector)

        elif tool_name == "browser_run_js":
            return await browser_tools.browser_run_js(tool_input["script"])

        elif tool_name == "browser_close":
            return await browser_tools.browser_close()

        elif tool_name == "notion_write":
            from tools.notion_tools import notion_write_note
            project = await db.get_active_project()
            project_name = project["name"] if project else "Agents (Ruche)"
            note = tool_input["note"]
            section = tool_input.get("section", "Note")
            ok = await notion_write_note(project_name, note, section)
            if ok:
                await db.log_action("admin", "notion_write", f"Note écrite dans Notion : {note[:80]}")
                return f"✅ Note écrite dans Notion — projet '{project_name}'."
            return "❌ Échec de l'écriture dans Notion (clé API configurée ?)."

        return f"Outil inconnu : {tool_name}"

    except Exception as e:
        logger.exception(f"Erreur tool {tool_name}")
        return f"Erreur lors de l'exécution de {tool_name} : {e}"


def _load_prompt(project: dict | None) -> str:
    """Charge le system prompt statique — ne change pas entre les appels (cache Anthropic)."""
    prompt_path = Path(__file__).parent.parent / "prompts" / "admin.md"
    template = prompt_path.read_text(encoding="utf-8")
    if project:
        ctx = f"Projet : {project['name']}\nDescription : {project['description']}\nRepo : {project['repo_path']}"
    else:
        ctx = "Aucun projet actif."
    return template.replace("{project_context}", ctx)


def _build_memory_context(user_message: str) -> str | None:
    """
    Recherche les précédents pertinents dans ChromaDB.
    Retourne un bloc texte court (~100 tokens max) ou None.
    Injecté comme message utilisateur, pas dans le system prompt,
    pour préserver le cache Anthropic sur la partie statique.
    """
    past_decisions = memory_store.search_similar_decisions(user_message, n=2)
    past_tasks = memory_store.search_similar_tasks(user_message, n=2)

    if not past_decisions and not past_tasks:
        return None

    lines = ["[Contexte mémoire]"]
    for d in past_decisions:
        lines.append(f"- Décision passée [{d['outcome']}] : {d['text'][:100]}")
    for t in past_tasks:
        lines.append(f"- Tâche déjà faite : {t['title']} → {t['result_summary'][:80]}")
    return "\n".join(lines)



def _apply_cache_to_history(history: list[dict]) -> list[dict]:
    """
    Marque les messages anciens avec cache_control=ephemeral.
    Anthropic cache tout le contenu jusqu'au dernier marqueur → les itérations
    suivantes de la boucle paient 0.30$/M au lieu de 3$/M pour ces tokens.
    On laisse les 2 derniers messages sans cache (ils changent à chaque tour).
    """
    if len(history) <= 2:
        return history

    import copy
    result = copy.deepcopy(history)

    # Marquer le message à l'index -3 (le plus récent des anciens)
    # Anthropic met en cache tout jusqu'au dernier marqueur rencontré
    target = result[-3]
    content = target.get("content")

    if isinstance(content, str):
        target["content"] = [{"type": "text", "text": content, "cache_control": {"type": "ephemeral"}}]
    elif isinstance(content, list) and content:
        # Ajouter cache_control sur le dernier bloc
        last = content[-1]
        if isinstance(last, dict):
            last["cache_control"] = {"type": "ephemeral"}

    return result

async def run_admin(user_message: str, conversation_history: list[dict], on_tool_call=None) -> tuple[str, list[dict]]:
    """
    Run the Admin agent with the given user message.
    Returns (assistant_response, updated_conversation_history).
    """
    agent = await db.get_agent("admin")
    if not agent or not agent["active"]:
        return "⚠️ L'Agent Admin est désactivé.", conversation_history

    project = await db.get_active_project()
    system_prompt = _load_prompt(project)  # statique → cacheable
    if agent.get("system_prompt_extra"):
        system_prompt += f"\n\n{agent['system_prompt_extra']}"

    # Injecte la mémoire comme préfixe du message utilisateur (ne pollue pas le cache)
    memory_ctx = _build_memory_context(user_message)
    if memory_ctx:
        full_message = f"{memory_ctx}\n\n{user_message}"
    else:
        full_message = user_message

    history = conversation_history + [{"role": "user", "content": full_message}]

    # Agentic loop
    max_iterations = 50
    for _ in range(max_iterations):
        # Marquer tous les messages sauf les 2 derniers comme cachés
        # → Anthropic les sert à 0.30$/M au lieu de 3$/M sur les itérations suivantes
        cached_history = _apply_cache_to_history(history)
        response = await llm_router.call_claude(
            messages=cached_history,
            system=system_prompt,
            tools=ADMIN_TOOLS,
            max_tokens=4096,
            agent="admin",
            project=project["name"] if project else None,
            request_summary=user_message[:50],
        )

        # Add assistant turn to history
        history.append({"role": "assistant", "content": response.content})

        if response.stop_reason == "end_turn":
            # Extract text response
            text = next(
                (block.text for block in response.content if hasattr(block, "text")),
                ""
            )
            # Toujours retourner quelque chose — l'utilisateur doit savoir que c'est fini
            if not text.strip():
                text = "✅ Terminé."
            return text, history

        if response.stop_reason == "tool_use":
            tool_results = []
            for block in response.content:
                if block.type == "tool_use":
                    if on_tool_call:
                        await on_tool_call(block.name)
                    result = await handle_tool_call(block.name, block.input)
                    # Tronquer les résultats longs pour éviter l'explosion de tokens dans la boucle
                    # (file reads, git diffs, etc. peuvent faire des milliers de tokens inutilement)
                    if len(result) > 2000:
                        result = result[:2000] + "\n... [tronqué — " + str(len(result) - 2000) + " caractères supprimés]"
                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": result,
                    })

            history.append({"role": "user", "content": tool_results})
            continue

        break

    return "⚠️ Limite d'itérations atteinte (50 étapes). La tâche était trop longue pour une seule session. Dis-moi **continuer** pour reprendre là où je me suis arrêté.", history

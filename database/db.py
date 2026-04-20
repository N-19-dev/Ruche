import aiosqlite
import json
import logging
from datetime import datetime, timedelta
from config import DB_PATH, APPROVAL_TIMEOUT_HOURS

logger = logging.getLogger(__name__)


async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript("""
            CREATE TABLE IF NOT EXISTS agents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                active INTEGER DEFAULT 1,
                allowed_tools TEXT DEFAULT '[]',
                system_prompt_extra TEXT DEFAULT '',
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                description TEXT DEFAULT '',
                repo_path TEXT DEFAULT '',
                status TEXT DEFAULT 'active',
                is_active INTEGER DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS risk_matrix (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                action_type TEXT UNIQUE NOT NULL,
                risk_level TEXT NOT NULL,
                requires_user_approval INTEGER DEFAULT 0,
                auto_approve_count INTEGER DEFAULT 0,
                updated_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS pending_approvals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_name TEXT NOT NULL,
                action_type TEXT NOT NULL,
                description TEXT NOT NULL,
                status TEXT DEFAULT 'pending',
                created_at TEXT DEFAULT (datetime('now')),
                expires_at TEXT NOT NULL,
                resolved_at TEXT
            );

            CREATE TABLE IF NOT EXISTS agent_actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_name TEXT NOT NULL,
                action_type TEXT NOT NULL,
                description TEXT NOT NULL,
                status TEXT DEFAULT 'done',
                created_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS cost_logs (
                id TEXT PRIMARY KEY,
                timestamp TEXT NOT NULL,
                agent TEXT NOT NULL,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                input_tokens INTEGER NOT NULL,
                output_tokens INTEGER NOT NULL,
                cost_usd REAL NOT NULL,
                task_id TEXT,
                project TEXT,
                request_summary TEXT
            );

            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT DEFAULT '',
                status TEXT DEFAULT 'pending',
                priority INTEGER DEFAULT 2,
                complexity TEXT DEFAULT 'simple',
                project TEXT,
                result TEXT DEFAULT '',
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS conversation_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT DEFAULT (datetime('now'))
            );
        """)

        # Seed agents
        agents = [
            ("admin", 1, '["manage_permissions","evaluate_risk","pause_agent","update_risk_matrix"]'),
            ("planner", 1, '["create_task","list_tasks"]'),
            ("builder", 1, '["run_code","git_commit"]'),
            ("watcher", 1, '["check_build","check_deps","send_alert"]'),
        ]
        for name, active, tools in agents:
            await db.execute(
                "INSERT OR IGNORE INTO agents (name, active, allowed_tools) VALUES (?, ?, ?)",
                (name, active, tools)
            )

        # Seed risk matrix
        risk_entries = [
            ("install_package", "low", 0),
            ("modify_file", "low", 0),
            ("create_api_endpoint", "medium", 1),
            ("access_secrets", "high", 1),
            ("delete_files", "high", 1),
            ("deploy_dev", "low", 0),
            ("deploy_production", "high", 1),
        ]
        for action_type, risk_level, requires in risk_entries:
            await db.execute(
                "INSERT OR IGNORE INTO risk_matrix (action_type, risk_level, requires_user_approval) VALUES (?, ?, ?)",
                (action_type, risk_level, requires)
            )

        await db.commit()
    logger.info("Database initialized.")


async def get_agent(name: str) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM agents WHERE name = ?", (name,)) as cur:
            row = await cur.fetchone()
            if row:
                d = dict(row)
                d["allowed_tools"] = json.loads(d["allowed_tools"])
                return d
    return None


async def update_agent(name: str, **kwargs):
    if not kwargs:
        return
    if "allowed_tools" in kwargs and isinstance(kwargs["allowed_tools"], list):
        kwargs["allowed_tools"] = json.dumps(kwargs["allowed_tools"])
    kwargs["updated_at"] = datetime.now().isoformat()
    cols = ", ".join(f"{k} = ?" for k in kwargs)
    vals = list(kwargs.values()) + [name]
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(f"UPDATE agents SET {cols} WHERE name = ?", vals)
        await db.commit()


async def get_all_agents() -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM agents") as cur:
            rows = await cur.fetchall()
            result = []
            for row in rows:
                d = dict(row)
                d["allowed_tools"] = json.loads(d["allowed_tools"])
                result.append(d)
            return result


async def get_active_project() -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM projects WHERE is_active = 1 LIMIT 1") as cur:
            row = await cur.fetchone()
            return dict(row) if row else None


async def get_all_projects() -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM projects ORDER BY is_active DESC, name") as cur:
            rows = await cur.fetchall()
            return [dict(r) for r in rows]


async def switch_project(project_name: str) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT id FROM projects WHERE name = ?", (project_name,)) as cur:
            row = await cur.fetchone()
            if not row:
                return False
        await db.execute("UPDATE projects SET is_active = 0")
        await db.execute(
            "UPDATE projects SET is_active = 1, updated_at = ? WHERE name = ?",
            (datetime.now().isoformat(), project_name)
        )
        await db.commit()
        return True


async def create_project(name: str, description: str = "", repo_path: str = "") -> dict:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO projects (name, description, repo_path) VALUES (?, ?, ?)",
            (name, description, repo_path)
        )
        await db.commit()
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM projects WHERE name = ?", (name,)) as cur:
            row = await cur.fetchone()
            return dict(row)


async def get_risk(action_type: str) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM risk_matrix WHERE action_type = ?", (action_type,)) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None


async def get_all_risks() -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM risk_matrix ORDER BY risk_level") as cur:
            rows = await cur.fetchall()
            return [dict(r) for r in rows]


async def update_risk(action_type: str, **kwargs):
    if not kwargs:
        return
    kwargs["updated_at"] = datetime.now().isoformat()
    cols = ", ".join(f"{k} = ?" for k in kwargs)
    vals = list(kwargs.values()) + [action_type]
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(f"UPDATE risk_matrix SET {cols} WHERE action_type = ?", vals)
        await db.commit()


async def create_pending_approval(agent_name: str, action_type: str, description: str) -> int:
    expires_at = (datetime.now() + timedelta(hours=APPROVAL_TIMEOUT_HOURS)).isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "INSERT INTO pending_approvals (agent_name, action_type, description, expires_at) VALUES (?, ?, ?, ?)",
            (agent_name, action_type, description, expires_at)
        )
        await db.commit()
        return cur.lastrowid


async def resolve_approval(approval_id: int, status: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE pending_approvals SET status = ?, resolved_at = ? WHERE id = ?",
            (status, datetime.now().isoformat(), approval_id)
        )
        await db.commit()


async def expire_pending_approvals(default_action: str = "rejected") -> list[dict]:
    """
    Rejette (ou approuve) les approbations dont le délai est dépassé.
    Retourne la liste des approbations expirées pour notifier l'utilisateur.
    default_action : 'rejected' (défaut) ou 'approved'
    """
    now = datetime.now().isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM pending_approvals WHERE status = 'pending' AND expires_at <= ?",
            (now,)
        ) as cur:
            expired = [dict(r) for r in await cur.fetchall()]

        if expired:
            ids = [r["id"] for r in expired]
            placeholders = ",".join("?" * len(ids))
            await db.execute(
                f"UPDATE pending_approvals SET status = ?, resolved_at = ? WHERE id IN ({placeholders})",
                [default_action, now, *ids]
            )
            await db.commit()

    return expired


async def get_pending_approvals() -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM pending_approvals WHERE status = 'pending' AND expires_at > ?",
            (datetime.now().isoformat(),)
        ) as cur:
            rows = await cur.fetchall()
            return [dict(r) for r in rows]


async def log_action(agent_name: str, action_type: str, description: str, status: str = "done"):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO agent_actions (agent_name, action_type, description, status) VALUES (?, ?, ?, ?)",
            (agent_name, action_type, description, status)
        )
        await db.commit()


async def insert_cost_log(record: dict):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """INSERT INTO cost_logs
               (id, timestamp, agent, provider, model, input_tokens, output_tokens, cost_usd, task_id, project, request_summary)
               VALUES (:id, :timestamp, :agent, :provider, :model, :input_tokens, :output_tokens, :cost_usd, :task_id, :project, :request_summary)""",
            record,
        )
        await db.commit()


async def query_costs(since: str) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM cost_logs WHERE timestamp >= ? ORDER BY timestamp DESC",
            (since,),
        ) as cur:
            rows = await cur.fetchall()
            return [dict(r) for r in rows]


async def get_recent_actions(hours: int = 24) -> list[dict]:
    since = (datetime.now() - timedelta(hours=hours)).isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM agent_actions WHERE created_at > ? ORDER BY created_at DESC LIMIT 50",
            (since,)
        ) as cur:
            rows = await cur.fetchall()
            return [dict(r) for r in rows]


# --- Tasks ---

async def create_task(
    title: str,
    description: str = "",
    priority: int = 2,
    complexity: str = "simple",
    project: str | None = None,
) -> dict:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "INSERT INTO tasks (title, description, priority, complexity, project) VALUES (?, ?, ?, ?, ?)",
            (title, description, priority, complexity, project),
        )
        await db.commit()
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM tasks WHERE id = ?", (cur.lastrowid,)) as c:
            row = await c.fetchone()
            return dict(row)


async def get_task(task_id: int) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None


async def get_tasks(status: str | None = None, project: str | None = None) -> list[dict]:
    query = "SELECT * FROM tasks WHERE 1=1"
    params: list = []
    if status:
        query += " AND status = ?"
        params.append(status)
    if project:
        query += " AND project = ?"
        params.append(project)
    query += " ORDER BY priority ASC, created_at ASC"
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(query, params) as cur:
            rows = await cur.fetchall()
            return [dict(r) for r in rows]


async def update_task(task_id: int, **kwargs):
    if not kwargs:
        return
    kwargs["updated_at"] = datetime.now().isoformat()
    cols = ", ".join(f"{k} = ?" for k in kwargs)
    vals = list(kwargs.values()) + [task_id]
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(f"UPDATE tasks SET {cols} WHERE id = ?", vals)
        await db.commit()


# --- Risk matrix evolution ---

async def get_approval(approval_id: int) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM pending_approvals WHERE id = ?", (approval_id,)
        ) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None


async def evolve_risk(action_type: str, approved: bool):
    """
    Adapte la matrice de risque selon les décisions répétées de l'utilisateur.
    - 3 approbations consécutives → auto-approve (requires_user_approval=0)
    - 1 refus → remet le compteur à zéro (garde le niveau de risque actuel)
    """
    risk = await get_risk(action_type)
    if not risk:
        return

    if approved:
        new_count = risk["auto_approve_count"] + 1
        if new_count >= 3 and risk["requires_user_approval"]:
            # Assez de confiance → auto-approve désormais
            await update_risk(
                action_type,
                requires_user_approval=0,
                auto_approve_count=new_count,
            )
            logger.info(f"Matrice de risque : '{action_type}' passé en auto-approve (3 approbations)")
        else:
            await update_risk(action_type, auto_approve_count=new_count)
    else:
        # Refus → reset du compteur, on garde requires_user_approval=1
        await update_risk(action_type, auto_approve_count=0)


# --- Conversation history ---

async def save_history(user_id: int, history: list[dict]):
    """Persiste l'historique de conversation en SQLite (remplace l'existant)."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM conversation_history WHERE user_id = ?", (user_id,))
        for msg in history[-40:]:
            await db.execute(
                "INSERT INTO conversation_history (user_id, role, content) VALUES (?, ?, ?)",
                (user_id, msg["role"], json.dumps(msg["content"], ensure_ascii=False))
            )
        await db.commit()


async def load_history(user_id: int) -> list[dict]:
    """Charge l'historique de conversation depuis SQLite."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT role, content FROM conversation_history WHERE user_id = ? ORDER BY id ASC",
            (user_id,)
        ) as cursor:
            rows = await cursor.fetchall()
    return [{"role": row["role"], "content": json.loads(row["content"])} for row in rows]


async def clear_history(user_id: int):
    """Supprime tout l'historique d'un utilisateur."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM conversation_history WHERE user_id = ?", (user_id,))
        await db.commit()

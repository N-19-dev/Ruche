"""
Outils de navigation browser headless via Playwright.
État persistant : la page survit entre les appels d'outils dans la même session.
"""

import logging

logger = logging.getLogger(__name__)

# --- État persistant du navigateur ---
_playwright = None
_browser = None
_page = None


async def _get_page():
    """Retourne la page active, crée le navigateur si nécessaire."""
    global _playwright, _browser, _page

    if _page is None:
        from playwright.async_api import async_playwright
        _playwright = await async_playwright().start()
        _browser = await _playwright.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        context = await _browser.new_context(
            viewport={"width": 1280, "height": 800},
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
        )
        _page = await context.new_page()
        logger.info("Navigateur Playwright démarré.")

    return _page


async def browser_navigate(url: str) -> str:
    """Navigue vers une URL. Retourne le titre et le statut HTTP."""
    page = await _get_page()
    try:
        resp = await page.goto(url, wait_until="domcontentloaded", timeout=20000)
        title = await page.title()
        status = resp.status if resp else "?"
        return f"✅ {url}\nTitre : {title} | Status : {status}"
    except Exception as e:
        return f"❌ Erreur navigation : {e}"


async def browser_screenshot(save_path: str = "/tmp/ruche_screenshot.png") -> tuple[str, str | None]:
    """
    Prend un screenshot de la page courante.
    Retourne (description, chemin_fichier).
    """
    page = await _get_page()
    try:
        await page.screenshot(path=save_path, full_page=False)
        url = page.url
        title = await page.title()
        desc = f"📸 {title}\n{url}"
        return desc, save_path
    except Exception as e:
        return f"❌ Erreur screenshot : {e}", None


async def browser_click(selector: str) -> str:
    """Clique sur un élément (CSS selector ou texte visible)."""
    page = await _get_page()
    try:
        try:
            await page.click(selector, timeout=5000)
        except Exception:
            await page.get_by_text(selector).first.click(timeout=5000)
        await page.wait_for_load_state("domcontentloaded", timeout=5000)
        return f"✅ Cliqué sur '{selector}'"
    except Exception as e:
        return f"❌ Impossible de cliquer sur '{selector}' : {e}"


async def browser_fill(selector: str, value: str) -> str:
    """Remplit un champ de formulaire."""
    page = await _get_page()
    try:
        await page.fill(selector, value, timeout=5000)
        return f"✅ Champ '{selector}' rempli"
    except Exception as e:
        return f"❌ Erreur fill '{selector}' : {e}"


async def browser_get_text(selector: str = "body") -> str:
    """Retourne le texte visible d'un élément (ou de toute la page)."""
    page = await _get_page()
    try:
        el = await page.query_selector(selector)
        if not el:
            return f"❌ Élément '{selector}' introuvable sur {page.url}"
        text = await el.inner_text()
        if len(text) > 3000:
            text = text[:3000] + f"\n... [{len(text) - 3000} caractères supprimés]"
        return text
    except Exception as e:
        return f"❌ Erreur get_text : {e}"


async def browser_run_js(script: str) -> str:
    """Exécute du JavaScript dans la page et retourne le résultat."""
    page = await _get_page()
    try:
        result = await page.evaluate(script)
        return str(result)[:2000]
    except Exception as e:
        return f"❌ Erreur JS : {e}"


async def browser_close() -> str:
    """Ferme le navigateur et réinitialise l'état."""
    global _playwright, _browser, _page
    try:
        if _browser:
            await _browser.close()
        if _playwright:
            await _playwright.stop()
    except Exception as e:
        logger.warning(f"Erreur fermeture browser : {e}")
    finally:
        _playwright = None
        _browser = None
        _page = None
    return "✅ Navigateur fermé."

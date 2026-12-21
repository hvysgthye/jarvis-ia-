"""
Herramientas reales de control de Google Chrome / Navegador vía Playwright + CDP (Fase 3).
"""

import base64
from concurrent.futures import ThreadPoolExecutor
from html import unescape
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Mapping, Optional
import urllib.parse

try:
    from playwright.sync_api import sync_playwright as _sync_playwright
except ImportError:  # pragma: no cover
    _sync_playwright = None  # type: ignore[assignment]

from .contracts import DesktopToolInvocationResult, DesktopToolSpec, RiskLevel


_SENSITIVE_BROWSER_ACTIONS = frozenset({"submit", "buy", "purchase", "pay", "publish", "post", "send"})
_SENSITIVE_TARGET_RE = re.compile(
    r"\b(?:comprar|pagar|finalizar\s+compra|checkout|submit|publicar|enviar|confirmar\s+pedido|eliminar|delete|transferir)\b",
    re.IGNORECASE,
)


def evaluate_interact_risk(action: str, selector_or_text: str = "", value: str = "") -> RiskLevel:
    """Evalúa dinámicamente si una interacción web requiere confirmación humana."""
    act = (action or "").strip().lower()
    if act in _SENSITIVE_BROWSER_ACTIONS:
        return RiskLevel.CONFIRM
    combined = f"{selector_or_text} {value}".strip()
    if combined and _SENSITIVE_TARGET_RE.search(combined):
        return RiskLevel.CONFIRM
    return RiskLevel.SAFE


def _validate_http_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        raise ValueError("La URL no puede estar vacía.")
    if "://" not in raw:
        raw = "https://" + raw
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"URL inválida (solo http/https permitidos): '{url}'")
    return raw


class ChromeBrowserToolkit:
    """Automatización real de Chrome/Chromium mediante Playwright en hilo dedicado (perfil persistente o CDP)."""

    def __init__(
        self,
        profile_dir: Optional[str] = None,
        cdp_url: Optional[str] = None,
        headless: Optional[bool] = None,
    ) -> None:
        self._profile_dir = Path(profile_dir or os.path.join("data", "chrome_profile")).resolve()
        self._cdp_url = (cdp_url if cdp_url is not None else os.environ.get("JARVIS_CHROME_CDP_URL", "")).strip()
        if headless is None:
            raw_hl = os.environ.get("JARVIS_BROWSER_HEADLESS", "false").strip().lower()
            self._headless = raw_hl in ("1", "true", "yes", "on")
        else:
            self._headless = bool(headless)
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="jarvis-playwright")
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._active_page_idx = 0

    def get_specs(self) -> List[DesktopToolSpec]:
        return [
            DesktopToolSpec(
                name="browser_open_url",
                description="Abre una URL http/https en el navegador Chrome de JARVIS.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "URL completa a abrir."},
                    },
                    "required": ["url"],
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Abrir URL {url}",
            ),
            DesktopToolSpec(
                name="browser_web_search",
                description="Realiza una búsqueda web en vivo y devuelve los mejores resultados con títulos, enlaces y resúmenes.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Consulta a buscar en internet."},
                    },
                    "required": ["query"],
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Buscar en la web: {query}",
            ),
            DesktopToolSpec(
                name="browser_read_page",
                description="Lee el título, texto limpio y enlaces principales de la pestaña actual o de una URL dada.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "url_or_current": {"type": "string", "description": "URL a leer, o vacío para leer la pestaña activa.", "default": ""},
                    },
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Leer página web",
            ),
            DesktopToolSpec(
                name="browser_list_tabs",
                description="Lista todas las pestañas abiertas en el navegador.",
                parameters_schema={"type": "object", "properties": {}},
                risk_level=RiskLevel.SAFE,
                summary_template="Listar pestañas del navegador",
            ),
            DesktopToolSpec(
                name="browser_switch_tab",
                description="Cambia la pestaña activa del navegador por su índice.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "index": {"type": "integer", "description": "Índice 0-based de la pestaña."},
                    },
                    "required": ["index"],
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Cambiar a pestaña {index}",
            ),
            DesktopToolSpec(
                name="browser_screenshot",
                description="Toma una captura visual de la pestaña activa del navegador.",
                parameters_schema={"type": "object", "properties": {}},
                risk_level=RiskLevel.SAFE,
                summary_template="Capturar pantalla del navegador",
            ),
            DesktopToolSpec(
                name="browser_interact",
                description="Interactúa con la página actual (click, type, scroll, hover, submit). Acciones sensibles piden confirmación.",
                parameters_schema={
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["click", "type", "scroll", "hover", "submit", "wait"]},
                        "selector_or_text": {"type": "string", "description": "Selector CSS o texto visible del elemento.", "default": ""},
                        "value": {"type": "string", "description": "Texto a escribir o cantidad de scroll.", "default": ""},
                    },
                    "required": ["action"],
                },
                risk_level=RiskLevel.SAFE,
                summary_template="Interactuar en Chrome ({action} {selector_or_text})",
            ),
        ]

    @staticmethod
    def evaluate_risk(name: str, arguments: Mapping[str, Any]) -> Optional[RiskLevel]:
        if name == "browser_interact":
            args = arguments or {}
            return evaluate_interact_risk(
                str(args.get("action") or ""),
                str(args.get("selector_or_text") or ""),
                str(args.get("value") or ""),
            )
        return None

    def _ensure_context_sync(self) -> Any:
        if _sync_playwright is None:
            raise RuntimeError("Playwright no está instalado en .venv.")
        if self._context is not None:
            try:
                _ = self._context.pages
                return self._context
            except Exception:  # noqa: BLE001
                self._context = None

        if self._pw is None:
            self._pw = _sync_playwright().start()

        if self._cdp_url:
            try:
                self._browser = self._pw.chromium.connect_over_cdp(self._cdp_url)
                if self._browser.contexts:
                    self._context = self._browser.contexts[0]
                else:
                    self._context = self._browser.new_context()
                return self._context
            except Exception:  # noqa: BLE001
                self._browser = None

        self._profile_dir.mkdir(parents=True, exist_ok=True)
        try:
            self._context = self._pw.chromium.launch_persistent_context(
                user_data_dir=str(self._profile_dir),
                channel="chrome",
                headless=self._headless,
            )
        except Exception:  # noqa: BLE001
            self._context = self._pw.chromium.launch_persistent_context(
                user_data_dir=str(self._profile_dir),
                headless=self._headless,
            )
        return self._context

    def _get_active_page_sync(self) -> Any:
        ctx = self._ensure_context_sync()
        pages = [p for p in ctx.pages if not p.is_closed()]
        if not pages:
            page = ctx.new_page()
            self._active_page_idx = 0
            return page
        if self._active_page_idx >= len(pages):
            self._active_page_idx = len(pages) - 1
        return pages[self._active_page_idx]

    def execute(self, name: str, arguments: Mapping[str, Any]) -> DesktopToolInvocationResult:
        args = dict(arguments or {})
        try:
            fut = self._executor.submit(self._dispatch_sync, name, args)
            return fut.result(timeout=45)
        except Exception as exc:  # noqa: BLE001
            return DesktopToolInvocationResult(ok=False, output_text="", error=f"Error en {name}: {exc}")

    def _dispatch_sync(self, name: str, args: Dict[str, Any]) -> DesktopToolInvocationResult:
        if name == "browser_open_url":
            url = _validate_http_url(str(args.get("url") or ""))
            page = self._get_active_page_sync()
            page.goto(url, wait_until="domcontentloaded", timeout=25000)
            title = page.title() or url
            return DesktopToolInvocationResult(
                ok=True,
                output_text=f"Página abierta: {title} ({page.url})",
                data={"url": page.url, "title": title},
            )

        if name == "browser_web_search":
            query = str(args.get("query") or "").strip()
            if not query:
                return DesktopToolInvocationResult(ok=False, output_text="", error="El parámetro 'query' es obligatorio.")
            search_url = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote_plus(query)}"
            page = self._get_active_page_sync()
            page.goto(search_url, wait_until="domcontentloaded", timeout=25000)
            results = page.evaluate(
                """() => {
                    const out = [];
                    const nodes = document.querySelectorAll('.result');
                    for (const n of nodes) {
                        const a = n.querySelector('a.result__a');
                        const s = n.querySelector('.result__snippet');
                        if (a) {
                            out.push({
                                title: (a.innerText || '').trim(),
                                url: a.href || '',
                                snippet: s ? (s.innerText || '').trim() : ''
                            });
                        }
                        if (out.length >= 8) break;
                    }
                    return out;
                }"""
            )
            if not results:
                body_text = unescape(page.inner_text("body")[:3000])
                return DesktopToolInvocationResult(
                    ok=True,
                    output_text=f"Búsqueda '{query}' ejecutada en {page.url}:\n{body_text}",
                    data={"query": query, "results": []},
                )
            lines = [f"{idx + 1}. {r['title']} — {r['url']}\n   {r['snippet']}" for idx, r in enumerate(results)]
            return DesktopToolInvocationResult(
                ok=True,
                output_text=f"Resultados para '{query}':\n" + "\n".join(lines),
                data={"query": query, "results": results},
            )

        if name == "browser_read_page":
            raw_url = str(args.get("url_or_current") or "").strip()
            page = self._get_active_page_sync()
            if raw_url:
                url = _validate_http_url(raw_url)
                page.goto(url, wait_until="domcontentloaded", timeout=25000)
            title = page.title() or page.url
            text = page.evaluate("() => (document.body ? document.body.innerText : '')") or ""
            cleaned = re.sub(r"\n{3,}", "\n\n", text).strip()[:8000]
            return DesktopToolInvocationResult(
                ok=True,
                output_text=f"{title} ({page.url})\n\n{cleaned}",
                data={"url": page.url, "title": title, "chars": len(cleaned)},
            )

        if name == "browser_list_tabs":
            ctx = self._ensure_context_sync()
            pages = [p for p in ctx.pages if not p.is_closed()]
            tabs = [
                {"index": idx, "title": p.title() or "(sin título)", "url": p.url, "active": idx == self._active_page_idx}
                for idx, p in enumerate(pages)
            ]
            lines = [f"[{t['index']}] {'* ' if t['active'] else ''}{t['title']} ({t['url']})" for t in tabs]
            return DesktopToolInvocationResult(
                ok=True,
                output_text="Pestañas abiertas:\n" + ("\n".join(lines) if lines else "(ninguna)"),
                data={"tabs": tabs},
            )

        if name == "browser_switch_tab":
            idx = int(args.get("index") or 0)
            ctx = self._ensure_context_sync()
            pages = [p for p in ctx.pages if not p.is_closed()]
            if idx < 0 or idx >= len(pages):
                return DesktopToolInvocationResult(ok=False, output_text="", error=f"Índice de pestaña fuera de rango: {idx}")
            self._active_page_idx = idx
            pages[idx].bring_to_front()
            return DesktopToolInvocationResult(
                ok=True,
                output_text=f"Pestaña activa [{idx}]: {pages[idx].title()} ({pages[idx].url})",
                data={"index": idx, "url": pages[idx].url},
            )

        if name == "browser_screenshot":
            page = self._get_active_page_sync()
            png_bytes = page.screenshot(type="png")
            b64 = base64.b64encode(png_bytes).decode("ascii")
            return DesktopToolInvocationResult(
                ok=True,
                output_text=f"Captura del navegador ({page.url}).",
                data={"url": page.url},
                image_base64=b64,
                image_mime_type="image/png",
            )

        if name == "browser_interact":
            action = str(args.get("action") or "").strip().lower()
            target = str(args.get("selector_or_text") or "").strip()
            value = str(args.get("value") or "")
            page = self._get_active_page_sync()

            if action == "scroll":
                delta = int(value) if value.lstrip("-").isdigit() else 600
                page.mouse.wheel(0, delta)
                return DesktopToolInvocationResult(ok=True, output_text=f"Scroll aplicado ({delta}px).")
            if action == "wait":
                ms = min(10000, max(100, int(value) if value.isdigit() else 1000))
                page.wait_for_timeout(ms)
                return DesktopToolInvocationResult(ok=True, output_text=f"Espera completada ({ms} ms).")
            if not target:
                return DesktopToolInvocationResult(ok=False, output_text="", error="selector_or_text es obligatorio.")

            locator = self._resolve_locator_sync(page, target)
            if action == "click":
                locator.click(timeout=10000)
                return DesktopToolInvocationResult(ok=True, output_text=f"Clic realizado en '{target}'.")
            if action == "hover":
                locator.hover(timeout=10000)
                return DesktopToolInvocationResult(ok=True, output_text=f"Cursor sobre '{target}'.")
            if action == "type":
                locator.fill(value, timeout=10000)
                return DesktopToolInvocationResult(ok=True, output_text=f"Texto ingresado en '{target}'.")
            if action == "submit":
                locator.press("Enter", timeout=10000)
                return DesktopToolInvocationResult(ok=True, output_text=f"Formulario enviado desde '{target}'.")
            return DesktopToolInvocationResult(ok=False, output_text="", error=f"Acción no soportada: {action}")

        return DesktopToolInvocationResult(ok=False, output_text="", error=f"Herramienta desconocida: {name}")

    @staticmethod
    def _resolve_locator_sync(page: Any, selector_or_text: str) -> Any:
        if selector_or_text.startswith(("#", ".", "[", "//")) or "=" in selector_or_text:
            return page.locator(selector_or_text).first
        by_text = page.get_by_text(selector_or_text, exact=False).first
        if by_text.count() > 0:
            return by_text
        return page.locator(selector_or_text).first

    def close(self) -> None:
        def _cleanup() -> None:
            if self._context is not None:
                try:
                    self._context.close()
                except Exception:  # noqa: BLE001
                    pass
                self._context = None
            if self._browser is not None:
                try:
                    self._browser.close()
                except Exception:  # noqa: BLE001
                    pass
                self._browser = None
            if self._pw is not None:
                try:
                    self._pw.stop()
                except Exception:  # noqa: BLE001
                    pass
                self._pw = None

        try:
            self._executor.submit(_cleanup).result(timeout=5)
        except Exception:  # noqa: BLE001
            pass
        self._executor.shutdown(wait=False)

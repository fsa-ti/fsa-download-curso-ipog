"""Login no Blackboard e sessão HTTP autenticada.

O login é feito por você, numa janela de navegador aberta pelo Playwright.
Depois disso os cookies ficam salvos em .sessao/cookies.json e as próximas
execuções reaproveitam a sessão sem abrir o navegador, enquanto ela for válida.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import requests

from .util import log

UA_PADRAO = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)
ROTA_USUARIO = "/learn/api/public/v1/users/me"
TEMPO_LOGIN = 15 * 60  # segundos


def importar_playwright():
    try:
        from playwright.sync_api import Error as ErroPlaywright
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        dica = "Rode: pip install -r requirements.txt"
        if "muito grande" in str(e) or "too long" in str(e).lower():
            dica = ("O caminho do ambiente Python é longo demais para o Windows. "
                    "Crie o .venv numa pasta de caminho curto (veja o README).")
        raise RuntimeError(f"Não consegui carregar o Playwright ({e}). {dica}") from e
    return sync_playwright, ErroPlaywright


def abrir_navegador(p, perfil: Path, ErroPlaywright):
    """Abre uma janela visível com perfil próprio (separado do seu navegador de sempre).
    Prefere o Chrome ou o Edge já instalados; o Chromium do Playwright é o último recurso."""
    ultimo_erro = None
    for canal in ("chrome", "msedge", None):
        try:
            opcoes = {"headless": False, "no_viewport": True}
            if canal:
                opcoes["channel"] = canal
            return p.chromium.launch_persistent_context(str(perfil), **opcoes)
        except ErroPlaywright as e:
            ultimo_erro = e
    raise RuntimeError(
        f"Não consegui abrir um navegador ({ultimo_erro}). Rode: python -m playwright install chromium"
    )


class SessaoExpirada(Exception):
    """O Blackboard respondeu 401: é preciso fazer login de novo."""


class Sessao:
    def __init__(self, base: str, pasta_sessao: Path):
        self.base = base.rstrip("/")
        self.pasta = pasta_sessao
        self.pasta.mkdir(parents=True, exist_ok=True)
        self.arq_cookies = self.pasta / "cookies.json"
        self.http = requests.Session()
        self.http.headers["User-Agent"] = UA_PADRAO
        self.link_inicial = self.base

    # ---------- login ----------
    def entrar(self, link_inicial: str, forcar: bool = False) -> None:
        self.link_inicial = link_inicial
        if not forcar and self._carregar_cookies() and self.autenticada():
            log("Sessão salva ainda é válida; não é preciso fazer login.")
            return
        self._login_no_navegador()
        if not self.autenticada():
            raise RuntimeError(
                "O login foi detectado no navegador, mas a sessão não funcionou fora dele. "
                "Envie o relatório para ajustarmos o código."
            )

    def relogar(self) -> None:
        log("\nA sessão do Blackboard expirou.")
        self.entrar(self.link_inicial, forcar=True)

    def autenticada(self) -> bool:
        try:
            r = self.http.get(self.base + ROTA_USUARIO, timeout=30)
        except requests.RequestException:
            return False
        return r.status_code == 200

    def _carregar_cookies(self) -> bool:
        if not self.arq_cookies.exists():
            return False
        try:
            dados = json.loads(self.arq_cookies.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        self.http.headers["User-Agent"] = dados.get("user_agent") or UA_PADRAO
        self.http.cookies.clear()
        for c in dados.get("cookies", []):
            self.http.cookies.set(c["name"], c["value"], domain=c.get("domain", ""), path=c.get("path", "/"))
        return True

    def _login_no_navegador(self) -> None:
        sync_playwright, ErroPlaywright = importar_playwright()
        with sync_playwright() as p:
            ctx = abrir_navegador(p, self.pasta / "perfil-navegador", ErroPlaywright)

            pagina = ctx.pages[0] if ctx.pages else ctx.new_page()
            pagina.goto(self.link_inicial)
            log("")
            log(">>> Faça login no Blackboard na janela do navegador que abriu.")
            log(">>> Eu detecto sozinho quando o login terminar (espero até 15 minutos).")

            inicio = time.time()
            proximo_aviso = inicio + 60
            ultimo_estado = "?"
            while True:
                logado, ultimo_estado = self._checar_login(ctx, ErroPlaywright)
                if logado:
                    break
                agora = time.time()
                if agora > inicio + TEMPO_LOGIN:
                    ctx.close()
                    raise RuntimeError(
                        f"Tempo esgotado esperando o login (última verificação: {ultimo_estado}). "
                        "Se você fez o login e mesmo assim deu isso, envie esta mensagem ao Claude."
                    )
                if agora > proximo_aviso:
                    log(f"   ...ainda aguardando o login ({int((agora - inicio) // 60)} min; "
                        f"última verificação: {ultimo_estado})")
                    proximo_aviso = agora + 60
                time.sleep(3)

            pagina = next((p for p in ctx.pages if not p.is_closed()), None) or ctx.new_page()
            user_agent = pagina.evaluate("navigator.userAgent")
            cookies = ctx.cookies()
            ctx.close()

        self.arq_cookies.write_text(
            json.dumps({"user_agent": user_agent, "cookies": cookies}, ensure_ascii=False),
            encoding="utf-8",
        )
        self._carregar_cookies()
        log("Login confirmado; sessão salva.\n")

    def _checar_login(self, ctx, ErroPlaywright) -> tuple[bool, str]:
        """Verifica o login de dois jeitos: pela API do contexto e por um fetch dentro da página."""
        estados = []
        try:
            status = ctx.request.get(self.base + ROTA_USUARIO).status
            if status == 200:
                return True, "API 200"
            estados.append(f"API {status}")
        except ErroPlaywright as e:
            estados.append(f"API erro {str(e)[:60]}")
        for pagina in ctx.pages:
            try:
                if pagina.is_closed() or not pagina.url.startswith(self.base):
                    continue
                status = pagina.evaluate(
                    "async (u) => (await fetch(u, {credentials: 'include'})).status",
                    self.base + ROTA_USUARIO,
                )
                if status == 200:
                    return True, "página 200"
                estados.append(f"página {status}")
            except ErroPlaywright as e:
                estados.append(f"página erro {str(e)[:60]}")
        urls = ", ".join(p.url.split("?")[0][:80] for p in ctx.pages if not p.is_closed()) or "nenhuma aba aberta"
        return False, "; ".join(estados) + f" | abas: {urls}"

    # ---------- HTTP ----------
    def get(self, url: str, **kw) -> requests.Response:
        kw.setdefault("timeout", 60)
        r = self.http.get(url, **kw)
        if r.status_code == 401 and url.startswith(self.base):
            r.close()
            raise SessaoExpirada(url)
        return r

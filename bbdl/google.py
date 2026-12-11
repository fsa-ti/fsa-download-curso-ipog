"""Login no Google para baixar gravações do Google Drive com acesso restrito.

Você faz o login numa janela de navegador (o mesmo perfil separado usado para o
Blackboard). Os cookies do Google ficam salvos em formato Netscape, que é o que o
yt-dlp lê, em ~/.bbdl/sessao/google_cookies.txt.
"""
from __future__ import annotations

import time
from pathlib import Path

from .sessao import TEMPO_LOGIN, abrir_navegador, importar_playwright
from .util import log

# Cookies que só existem com uma conta Google conectada.
COOKIES_DE_LOGIN = {"SID", "__Secure-1PSID", "__Secure-3PSID"}
DOMINIOS_GOOGLE = ("google.com", "googleusercontent.com", "youtube.com")


def login_google(pasta_sessao: Path, destino: Path, url_teste: str | None = None) -> None:
    sync_playwright, ErroPlaywright = importar_playwright()
    with sync_playwright() as p:
        ctx = abrir_navegador(p, pasta_sessao / "perfil-navegador", ErroPlaywright)
        pagina = ctx.pages[0] if ctx.pages else ctx.new_page()
        pagina.goto(url_teste or "https://drive.google.com/")
        log("")
        log(">>> Faça login no Google na janela que abriu, com a conta que tem acesso às gravações")
        log(">>> (normalmente a conta da instituição). Eu detecto sozinho quando terminar.")
        if url_teste:
            log(">>> Depois do login, a gravação de teste deve abrir no Drive sem pedir acesso.")

        inicio, proximo_aviso = time.time(), time.time() + 60
        while True:
            cookies = ctx.cookies()
            logado = any(c["name"] in COOKIES_DE_LOGIN and c["domain"].endswith("google.com") for c in cookies)
            abas = [pg.url for pg in ctx.pages if not pg.is_closed()]
            na_tela_de_login = any("accounts.google.com" in u for u in abas)
            if logado and not na_tela_de_login:
                time.sleep(3)  # deixa o Drive terminar de gravar os cookies
                cookies = ctx.cookies()
                break
            agora = time.time()
            if agora > inicio + TEMPO_LOGIN:
                ctx.close()
                raise RuntimeError(
                    "Tempo esgotado esperando o login no Google. Se o Google recusou o login nessa janela "
                    "(\"este navegador pode não ser seguro\"), use a opção --cookies-google com um arquivo "
                    "cookies.txt exportado do seu navegador (veja o README)."
                )
            if agora > proximo_aviso:
                log(f"   ...ainda aguardando o login no Google ({int((agora - inicio) // 60)} min)")
                proximo_aviso = agora + 60
            time.sleep(3)
        ctx.close()

    salvar_netscape(cookies, destino)
    log(f"Login no Google confirmado; cookies salvos em {destino}\n")


def salvar_netscape(cookies: list[dict], destino: Path) -> None:
    """Grava os cookies do Google no formato cookies.txt (Netscape) que o yt-dlp entende."""
    linhas = ["# Netscape HTTP Cookie File", "# Gerado pelo baixador do Blackboard. Não compartilhe.", ""]
    for c in cookies:
        dominio = c.get("domain", "")
        if not dominio.lstrip(".").endswith(DOMINIOS_GOOGLE):
            continue
        expira = int(c.get("expires") or 0)
        if expira < 0:
            expira = 0
        linhas.append("\t".join([
            dominio,
            "TRUE" if dominio.startswith(".") else "FALSE",
            c.get("path", "/"),
            "TRUE" if c.get("secure") else "FALSE",
            str(expira),
            c["name"],
            c["value"],
        ]))
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text("\n".join(linhas) + "\n", encoding="utf-8")

"""Login no Google para baixar gravações do Google Drive com acesso restrito.

Você faz o login numa janela de navegador (o mesmo perfil separado usado para o
Blackboard). Os cookies do Google ficam salvos em formato Netscape em
~/.bbdl/sessao/google_cookies.txt.

O Google invalida esses cookies depois de algumas horas, mesmo que a data de
validade deles seja longa. Por isso a sessão é sempre testada com um acesso real
ao Drive (`sessao_valida`), e não pela existência dos cookies.
"""
from __future__ import annotations

import http.cookiejar
import time
from pathlib import Path
from urllib.parse import urlsplit

import requests

from .sessao import TEMPO_LOGIN, UA_PADRAO, abrir_navegador, importar_playwright
from .util import log

DOMINIOS_GOOGLE = ("google.com", "googleusercontent.com", "youtube.com")
URL_DRIVE = "https://drive.google.com/drive/my-drive"
# Com a conta conectada, vai direto para o Drive; sem ela, mostra a tela de login.
URL_LOGIN = "https://accounts.google.com/ServiceLogin?continue=" + URL_DRIVE


def criar_sessao(arquivo: str | Path | None, user_agent: str | None = None) -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = user_agent or UA_PADRAO
    if arquivo:
        jar = http.cookiejar.MozillaCookieJar(str(arquivo))
        jar.load(ignore_discard=True, ignore_expires=True)
        for c in jar:
            if not c.expires:  # cookie de sessão: com 0 o Python o trataria como vencido e não o enviaria
                c.expires, c.discard = None, True
        s.cookies = jar
    return s


def salvar_sessao(s: requests.Session) -> None:
    """Guarda os cookies que o Google renovou durante o uso, para a sessão durar mais."""
    if isinstance(s.cookies, http.cookiejar.MozillaCookieJar) and s.cookies.filename:
        s.cookies.save(ignore_discard=True, ignore_expires=True)


def pede_login(resposta: requests.Response) -> bool:
    """O Google redirecionou para a tela de login em vez de entregar o que foi pedido."""
    return urlsplit(resposta.url).netloc.lower() == "accounts.google.com"


def sessao_valida(s: requests.Session) -> bool:
    try:
        with s.get(URL_DRIVE, timeout=30, stream=True) as r:
            return r.status_code == 200 and urlsplit(r.url).netloc.lower() == "drive.google.com"
    except requests.RequestException:
        return False


def login_google(pasta_sessao: Path, destino: Path) -> None:
    """Abre o navegador e só termina quando os cookies funcionarem de fato no Drive.
    Se a conta ainda estiver conectada no perfil, a janela fecha sozinha em segundos."""
    sync_playwright, ErroPlaywright = importar_playwright()
    with sync_playwright() as p:
        ctx = abrir_navegador(p, pasta_sessao / "perfil-navegador", ErroPlaywright)
        try:
            pagina = ctx.pages[0] if ctx.pages else ctx.new_page()
            user_agent = pagina.evaluate("navigator.userAgent")
            pagina.goto(URL_LOGIN)
            log("")
            log(">>> Se a janela pedir, faça login no Google com a conta que tem acesso às gravações")
            log(">>> (normalmente a conta da instituição). Eu detecto sozinho quando terminar.")

            inicio, proximo_aviso = time.time(), time.time() + 60
            while True:
                abas = [urlsplit(pg.url).netloc for pg in ctx.pages if not pg.is_closed()]
                if not abas:
                    raise RuntimeError("A janela do navegador foi fechada antes de o login no Google terminar.")
                if "drive.google.com" in abas:
                    salvar_netscape(ctx.cookies(), destino)
                    if sessao_valida(criar_sessao(destino, user_agent)):
                        break
                agora = time.time()
                if agora > inicio + TEMPO_LOGIN:
                    raise RuntimeError(
                        "Tempo esgotado esperando o login no Google. Se o Google recusou o login nessa janela "
                        "(\"este navegador pode não ser seguro\"), use a opção --cookies-google com um arquivo "
                        "cookies.txt exportado do seu navegador (veja o README)."
                    )
                if agora > proximo_aviso:
                    log(f"   ...ainda aguardando o login no Google ({int((agora - inicio) // 60)} min)")
                    proximo_aviso = agora + 60
                pagina_viva = next(pg for pg in ctx.pages if not pg.is_closed())
                pagina_viva.wait_for_timeout(3000)  # diferente de time.sleep, mantém as abas atualizadas
        except ErroPlaywright as e:
            raise RuntimeError(f"O login no Google foi interrompido: {str(e).splitlines()[0]}") from e
        finally:
            try:
                ctx.close()
            except ErroPlaywright:
                pass
    log("Login no Google confirmado.\n")


def salvar_netscape(cookies: list[dict], destino: Path) -> None:
    """Grava os cookies do Google no formato cookies.txt (Netscape)."""
    linhas = ["# Netscape HTTP Cookie File", "# Gerado pelo baixador do Blackboard. Não compartilhe.", ""]
    for c in cookies:
        dominio = c.get("domain", "")
        if not dominio.lstrip(".").endswith(DOMINIOS_GOOGLE):
            continue
        linhas.append("\t".join([
            dominio,
            "TRUE" if dominio.startswith(".") else "FALSE",
            c.get("path", "/"),
            "TRUE" if c.get("secure") else "FALSE",
            str(max(int(c.get("expires") or 0), 0)),
            c["name"],
            c["value"],
        ]))
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text("\n".join(linhas) + "\n", encoding="utf-8")

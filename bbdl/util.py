"""Funções pequenas usadas em todo o projeto."""
from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

_INVALIDOS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]")
_QUERY = re.compile(r"\?[^\s\"'<>)\]]*")
_COOKIE = re.compile(r"(?i)\b(BbRouter|JSESSIONID|AWSELB\w*|s_session_id|xsrf\w*)=[^;\s\"']+")

# Títulos que o Blackboard dá a documentos sem nome próprio: nesses casos
# usamos o título da pasta pai para nomear os arquivos.
TITULOS_GENERICOS = {"", "ultradocumentbody", "documento", "document", "sem título"}


def nome_seguro(texto: str | None, limite: int = 120) -> str:
    """Transforma um título em um nome de arquivo/pasta válido no Windows."""
    t = _EMOJI.sub("", texto or "")
    t = re.sub(r"\s*:\s*", " - ", t)          # "Unidade 1: Liderança" -> "Unidade 1 - Liderança"
    t = re.sub(r"[?*\"<>]", "", t)
    t = _INVALIDOS.sub("-", t)                 # / \ | e caracteres de controle
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"(\s-\s)+", " - ", t).strip(" .-")
    t = t[:limite].rstrip(" .")
    return t or "sem-nome"


def titulo_generico(titulo: str | None) -> bool:
    return (titulo or "").strip().lower() in TITULOS_GENERICOS


def sem_query(url: str) -> str:
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, p.path, "", ""))


def higienizar(texto: str | None) -> str:
    """Remove query strings (tokens de acesso) e cookies de um texto para o relatório."""
    if not texto:
        return ""
    return _COOKIE.sub(r"\1=<removido>", _QUERY.sub("?…", str(texto)))


def nome_do_cabecalho(content_disposition: str | None) -> str | None:
    if not content_disposition:
        return None
    m = re.search(r"filename\*\s*=\s*([^']*)'[^']*'([^;]+)", content_disposition, re.I)
    if m:
        return unquote(m.group(2).strip().strip('"'), encoding=m.group(1) or "utf-8", errors="replace")
    m = re.search(r'filename\s*=\s*"?([^";]+)"?', content_disposition, re.I)
    if m:
        return m.group(1).strip()
    return None


def nome_da_url(url: str) -> str:
    return unquote(Path(urlsplit(url).path).name)


def configurar_console() -> None:
    for fluxo in (sys.stdout, sys.stderr):
        try:
            fluxo.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def log(msg: str = "") -> None:
    print(msg, flush=True)

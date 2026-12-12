"""Funções pequenas usadas em todo o projeto."""
from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

_INVALIDOS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]")
_QUERY = re.compile(r"\?[^\s\"'<>)\]]*")
_DATA_FINAL = re.compile(r" - \d{1,2}-\d{1,2}-\d{2,4}$")
_VIDEO_YT = re.compile(r"[?&](v=[\w-]{11})(?![\w-])")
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
    return encurtar(t, limite) or "sem-nome"


def encurtar(nome: str, limite: int) -> str:
    """Corta o nome sem perder a data do final ("... - 13-10-26"), que diferencia as aulas gravadas."""
    if len(nome) <= limite:
        return nome
    data = _DATA_FINAL.search(nome)
    if not data:
        return nome[:limite].rstrip(" .")
    return nome[: limite - len(data.group(0))].rstrip(" .-") + data.group(0)


def titulo_generico(titulo: str | None) -> bool:
    return (titulo or "").strip().lower() in TITULOS_GENERICOS


def sem_query(url: str) -> str:
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, p.path, "", ""))


def higienizar(texto: str | None) -> str:
    """Remove query strings (tokens de acesso) e cookies de um texto para o relatório."""
    if not texto:
        return ""

    def query(m: re.Match) -> str:
        video = _VIDEO_YT.search(m.group(0))  # o id do vídeo no YouTube não é segredo e identifica a falha
        return f"?{video.group(1)}" if video else "?…"

    return _COOKIE.sub(r"\1=<removido>", _QUERY.sub(query, str(texto)))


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

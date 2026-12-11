"""Percorre o conteúdo do curso, recria a estrutura de pastas e baixa cada recurso.

Para ensinar o programa a lidar com um tipo novo de conteúdo, o ponto de entrada
é `Baixador.processar` (tipos do Blackboard) e `Baixador._processar_html`
(o que aparece dentro de documentos e páginas incorporadas).
"""
from __future__ import annotations

import html as html_lib
import http.cookiejar
import json
import mimetypes
import re
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from .blackboard import Blackboard
from .relatorio import Item, Relatorio
from .sessao import SessaoExpirada
from .util import log, nome_da_url, nome_do_cabecalho, nome_seguro, sem_query, titulo_generico

CONTAINERS = {
    "resource/x-bb-folder",
    "resource/x-bb-lesson",
    "resource/x-bb-module-page",
    "resource/x-bb-lesson-plan",
}
DOCUMENTOS = {"resource/x-bb-document", "resource/x-bb-blankpage", "resource/x-bb-item"}
IGNORADOS = {
    "resource/x-bb-asmt-test-link": "avaliação/prova (não há arquivo para baixar)",
    "resource/x-bb-assignment": "tarefa (não há arquivo para baixar)",
    "resource/x-bb-asmt-survey-link": "pesquisa/questionário",
    "resource/x-bb-courselink": "atalho para outra área do curso",
    "resource/x-bb-forumlink": "fórum",
    "resource/x-bb-toollink": "ferramenta do Blackboard",
    "resource/x-bb-syllabus": "plano de curso do Blackboard",
}
HOSTS_VIDEO = (
    "vimeo.com", "youtube.com", "youtu.be", "youtube-nocookie.com", "kaltura.com",
    "panopto.com", "wistia.com", "wistia.net", "loom.com", "dailymotion.com",
    "streamable.com", "vidyard.com", "microsoftstream.com",
)
EXT_MIDIA = (".mp4", ".m4v", ".mov", ".webm", ".mkv", ".mp3", ".m4a", ".wav", ".ogg", ".aac")
ERROS_TEMPORARIOS = re.compile(
    r"HTTP Error (429|500|502|503|504)|timed out|Read timed out|Connection (reset|aborted)|"
    r"Remote end closed|IncompleteRead",
    re.I,
)
MAX_PROFUNDIDADE_HTML = 2
URL_DOWNLOAD_DRIVE = "https://drive.usercontent.google.com/download"


@dataclass
class Opcoes:
    simular: bool = False          # só mapear, sem baixar
    sem_videos: bool = False
    qualidade: int = 1080
    pausa_videos: int = 45         # segundos entre um vídeo e outro
    esperas_bloqueio: tuple = (300, 900, 1800)  # esperas quando o servidor de vídeo recusa
    ffmpeg: str | None = None
    cookies_google: str | None = None      # cookies.txt do Google, para gravações restritas do Drive
    cookies_navegador: str | None = None   # alternativa: o yt-dlp lê os cookies do navegador (ex.: firefox)


class Baixador:
    def __init__(self, bb: Blackboard, curso_id: str, raiz: Path, rel: Relatorio, op: Opcoes):
        self.bb = bb
        self.s = bb.s
        self.base = bb.base
        self.curso_id = curso_id
        self.raiz = raiz
        self.rel = rel
        self.op = op
        self.vistos: set[str] = set()
        self.nomes_usados: dict[str, str] = {}  # caminho sem extensão -> url que o ocupou
        self._google: requests.Session | None = None
        self.drive_feitos: dict[str, str] = {}  # id do arquivo no Drive -> onde foi salvo

    def _reservar(self, pasta: Path, nome: str, url: str) -> str:
        """Garante nomes diferentes para recursos diferentes com o mesmo título: 'X', 'X (2)'...
        A ordem do curso é sempre a mesma, então o nome escolhido se repete nas próximas execuções."""
        chave_url = sem_query(url)
        candidato, n = nome, 1
        while True:
            chave = str(pasta / candidato).lower()
            dono = self.nomes_usados.get(chave)
            if dono is None or dono == chave_url:
                self.nomes_usados[chave] = chave_url
                return candidato
            n += 1
            candidato = f"{nome} ({n})"

    # ================================================================
    # Estrutura do curso
    # ================================================================
    def processar(self, dado: dict, pasta: Path, titulo_pai: str, nivel: int = 0) -> None:
        handler = (dado.get("contentHandler") or {}).get("id", "") or "(sem tipo)"
        titulo = (dado.get("title") or "").strip() or "sem título"
        item = Item(id=dado.get("id", "?"), titulo=titulo, tipo=handler, pasta=self._rel(pasta))
        self.rel.mapa.append(f"{'  ' * nivel}- {titulo} `[{handler}]`")
        log(f"{'  ' * nivel}• {titulo}  [{handler.replace('resource/', '')}]")

        try:
            if handler in CONTAINERS or dado.get("hasChildren"):
                subpasta = pasta / self.nome_pasta(dado)
                if handler not in CONTAINERS:
                    # Item que não é pasta mas tem filhos: trata o próprio conteúdo e desce.
                    self._despachar(dado, handler, item, subpasta, titulo, titulo_pai)
                for filho in self.bb.filhos(self.curso_id, dado["id"]):
                    self.processar(filho, subpasta, titulo, nivel + 1)
                return
            self._despachar(dado, handler, item, pasta, titulo, titulo_pai)
        except SessaoExpirada:
            raise
        except KeyboardInterrupt:
            raise
        except Exception as e:  # noqa: BLE001 — tudo que falha vai para o relatório
            self.rel.falha(item, "erro inesperado ao processar o item", _resumo_erro(e),
                           detalhe=_trecho_item(dado))

    @staticmethod
    def nome_pasta(dado: dict) -> str:
        pos = dado.get("position")
        prefixo = f"{int(pos) + 1:02d} - " if isinstance(pos, int) else ""
        return prefixo + nome_seguro(dado.get("title"))

    def _despachar(self, dado, handler, item, pasta, titulo, titulo_pai):
        if handler == "resource/x-bb-file":
            self._item_arquivo(dado, item, pasta, titulo)
        elif handler in DOCUMENTOS:
            self._item_documento(dado, item, pasta, titulo, titulo_pai)
        elif handler == "resource/x-bb-externallink":
            self._item_link_externo(dado, item, pasta, titulo)
        elif handler in IGNORADOS:
            self.rel.ignorado(item, IGNORADOS[handler])
        elif "blti" in handler or "lti" in handler:
            self.rel.aviso(item, "ferramenta externa (LTI) não é baixada; se ela tiver vídeo ou "
                                 "arquivo que você precisa, envie o relatório", detalhe=_trecho_item(dado))
        else:
            self.rel.nao_suportado(item, "tipo de conteúdo que o programa ainda não sabe tratar",
                                   detalhe=_trecho_item(dado))

    # ================================================================
    # Tipos de item
    # ================================================================
    def _item_arquivo(self, dado, item, pasta, titulo):
        anexos = self.bb.anexos(self.curso_id, dado["id"])
        if not anexos:
            self.rel.falha(item, "item do tipo arquivo sem anexos na API", "lista de anexos vazia",
                           detalhe=_trecho_item(dado))
            return
        for anexo in anexos:
            nome_original = anexo.get("fileName") or titulo
            ext = Path(nome_original).suffix
            base_titulo = titulo
            if ext and base_titulo.lower().endswith(ext.lower()):  # título já traz a extensão
                base_titulo = base_titulo[: -len(ext)]
            # Um anexo só: usa o título que aparece no curso; vários: o nome original de cada um.
            nome = f"{nome_seguro(base_titulo)}{ext}" if len(anexos) == 1 else nome_seguro(nome_original)
            url = self.bb.url_anexo(self.curso_id, dado["id"], anexo["id"])
            self._baixar_arquivo(url, pasta / nome, item, f"arquivo {nome}")

    def _item_documento(self, dado, item, pasta, titulo, titulo_pai):
        nome_base = titulo_pai if titulo_generico(titulo) else titulo
        corpo = dado.get("body") or ""
        achados = self._processar_html(corpo, self.base + "/", pasta, nome_base, item, 0)
        anexos = self.bb.anexos(self.curso_id, dado["id"])
        for anexo in anexos:
            nome = nome_seguro(anexo.get("fileName") or nome_base)
            url = self.bb.url_anexo(self.curso_id, dado["id"], anexo["id"])
            self._baixar_arquivo(url, pasta / nome, item, f"anexo {nome}")

        if len(_texto_visivel(corpo)) > 40:
            self._salvar_texto(corpo, pasta / f"{nome_seguro(nome_base)} - texto.html", item, titulo)
        elif achados == 0 and not anexos:
            self.rel.aviso(item, "documento sem arquivo, mídia ou texto reconhecido",
                           detalhe=_trecho_item(dado))

    def _item_link_externo(self, dado, item, pasta, titulo):
        url = (dado.get("contentHandler") or {}).get("url", "")
        if not url:
            self.rel.falha(item, "link externo sem URL", "campo contentHandler.url vazio", detalhe=_trecho_item(dado))
        elif _eh_video(url):
            self._baixar_video(url, pasta, titulo, item, referer=self.base + "/")
        elif urlsplit(url).path.lower().endswith(EXT_MIDIA + (".pdf", ".pptx", ".docx", ".xlsx", ".zip")):
            self._baixar_arquivo(url, pasta / nome_seguro(nome_da_url(url)), item, "arquivo de link externo")
        else:
            self._anotar_link(pasta, titulo, url, item)

    # ================================================================
    # Conteúdo HTML (corpo de documentos e páginas incorporadas)
    # ================================================================
    def _processar_html(self, html, url_base, pasta, nome_base, item, profundidade) -> int:
        """Procura arquivos, vídeos e páginas incorporadas no HTML. Retorna quantos recursos achou."""
        if not html:
            return 0
        sopa = BeautifulSoup(html, "html.parser")
        achados = 0
        for tag in sopa.find_all(["a", "iframe", "video", "audio", "source", "embed", "object"]):
            atributo = {"a": "href", "object": "data"}.get(tag.name, "src")
            bruto = (tag.get(atributo) or "").strip()
            if not bruto or bruto.startswith(("#", "mailto:", "javascript:", "tel:", "data:")):
                continue
            bruto = bruto.replace("@X@EmbeddedFile.requestUrlStub@X@", self.base + "/")
            bruto = bruto.replace("@X@EmbeddedFile.location@X@", "")
            url = urljoin(url_base, bruto)
            chave = sem_query(url)
            if chave in self.vistos:
                continue
            self.vistos.add(chave)
            info = _bbfile(tag)

            nome = nome_base if achados == 0 else f"{nome_base} ({achados + 1})"
            if _eh_video(url):
                achados += 1
                self._baixar_video(url, pasta, nome, item, referer=url_base)
            elif tag.name in ("video", "audio", "source", "embed", "object"):
                achados += 1
                destino = pasta / (nome_seguro(nome) + (Path(urlsplit(url).path).suffix or ".mp4"))
                self._baixar_arquivo(url, destino, item, f"mídia <{tag.name}>")
            elif self._eh_blackboard(url):
                achados += 1
                self._recurso_blackboard(url, pasta, nome, item, info, profundidade)
            elif tag.name == "iframe":
                achados += 1
                self._baixar_video(url, pasta, nome, item, referer=url_base, iframe_desconhecido=True)
            else:
                self._anotar_link(pasta, tag.get_text(" ", strip=True) or nome_da_url(url) or url, url, item)
        return achados

    def _recurso_blackboard(self, url, pasta, nome, item, info, profundidade):
        """Arquivo hospedado no Blackboard (bbcswebdav): pode ser um arquivo ou uma página HTML com vídeo."""
        try:
            r = self.s.get(url, stream=True, allow_redirects=True)
        except SessaoExpirada:
            self.s.relogar()
            r = self.s.get(url, stream=True, allow_redirects=True)
        with r:
            if r.status_code != 200:
                self.rel.falha(item, "arquivo do Blackboard não abriu", f"HTTP {r.status_code}", url=url)
                return
            tipo = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if tipo in ("text/html", "application/xhtml+xml") and profundidade < MAX_PROFUNDIDADE_HTML:
                html = r.text
                achados = self._processar_html(html, r.url, pasta, nome, item, profundidade + 1)
                if achados == 0:
                    self._salvar_texto(html, pasta / f"{nome_seguro(nome)}.html", item, nome)
                    self.rel.aviso(item, "página HTML incorporada sem vídeo/arquivo reconhecido (salva como .html)",
                                   url=url, detalhe=html[:1500])
                return

            nome_arquivo = (
                info.get("linkName") or info.get("fileName")
                or nome_do_cabecalho(r.headers.get("Content-Disposition"))
                or nome_da_url(r.url)
            )
            ext = Path(nome_arquivo).suffix or mimetypes.guess_extension(tipo) or ""
            destino = pasta / (nome_seguro(Path(nome_arquivo).stem) + ext)
            self._salvar_resposta(r, destino, item, f"arquivo {destino.name}", url)

    # ================================================================
    # Downloads
    # ================================================================
    def _baixar_arquivo(self, url, destino: Path, item, acao):
        destino = destino.with_name(self._reservar(destino.parent, destino.stem, url) + destino.suffix)
        if _existe(destino):
            self.rel.existente(item, f"{acao} (já existia)", destino=self._rel(destino))
            return
        if self.op.simular:
            self.rel.planejado(item, acao, url=url, destino=self._rel(destino))
            return
        try:
            r = self.s.get(url, stream=True, allow_redirects=True)
        except SessaoExpirada:
            self.s.relogar()
            r = self.s.get(url, stream=True, allow_redirects=True)
        with r:
            if r.status_code != 200:
                self.rel.falha(item, f"{acao}: download recusado", f"HTTP {r.status_code}", url=url)
                return
            self._salvar_resposta(r, destino, item, acao, url)

    def _salvar_resposta(self, r, destino: Path, item, acao, url):
        if _existe(destino):
            self.rel.existente(item, f"{acao} (já existia)", destino=self._rel(destino))
            return
        if self.op.simular:
            self.rel.planejado(item, acao, url=url, destino=self._rel(destino))
            return
        destino.parent.mkdir(parents=True, exist_ok=True)
        parcial = destino.with_name(destino.name + ".part")
        try:
            with open(parcial, "wb") as f:
                for bloco in r.iter_content(1 << 20):
                    f.write(bloco)
            parcial.replace(destino)
        except Exception as e:  # noqa: BLE001
            parcial.unlink(missing_ok=True)
            self.rel.falha(item, f"{acao}: erro ao salvar", _resumo_erro(e), url=url)
            return
        self.rel.ok(item, acao, destino=self._rel(destino))

    def _baixar_video(self, url, pasta: Path, nome, item, referer, iframe_desconhecido=False):
        nome = self._reservar(pasta, nome_seguro(nome), url)
        destino = pasta / f"{nome}.mp4"
        id_drive = _id_drive(url)
        if id_drive:  # vários links do curso podem apontar para a mesma gravação no Drive
            if id_drive in self.drive_feitos:
                self.rel.existente(item, f"mesma gravação do Drive de {Path(self.drive_feitos[id_drive]).name}",
                                   destino=self.drive_feitos[id_drive])
                return
            self.drive_feitos[id_drive] = self._rel(destino)
        existente = _video_existente(pasta, nome_seguro(nome))
        if existente:
            self.rel.existente(item, f"vídeo {existente.name} (já existia)", destino=self._rel(existente))
            return
        if self.op.sem_videos:
            self.rel.ignorado(item, "vídeo pulado (--sem-videos)", url=url)
            return
        if self.op.simular:
            self.rel.planejado(item, f"vídeo {destino.name}", url=url, destino=self._rel(destino))
            return
        if _id_drive(url):
            self._baixar_drive(url, pasta, nome, item)
            return

        from yt_dlp import YoutubeDL
        from yt_dlp.utils import DownloadError

        q = self.op.qualidade
        opcoes = {
            "format": f"bv*[height<={q}]+ba/b[height<={q}]/bv*+ba/b",
            "merge_output_format": "mp4",
            "outtmpl": str(pasta / nome_seguro(nome)) + ".%(ext)s",
            "http_headers": {"Referer": referer},
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "retries": 5,
            "fragment_retries": 10,
            "socket_timeout": 20,
            "concurrent_fragment_downloads": 4,
        }
        if self.op.ffmpeg:
            opcoes["ffmpeg_location"] = self.op.ffmpeg
        eh_google = _eh_google(url)
        if eh_google and self.op.cookies_google:
            opcoes["cookiefile"] = self.op.cookies_google
        elif eh_google and self.op.cookies_navegador:
            opcoes["cookiesfrombrowser"] = (self.op.cookies_navegador,)
        pasta.mkdir(parents=True, exist_ok=True)

        esperas = list(self.op.esperas_bloqueio)
        for tentativa in range(len(esperas) + 1):
            try:
                with YoutubeDL(opcoes) as ydl:
                    ydl.download([url])
                break
            except DownloadError as e:
                msg = str(e)
                _limpar_parciais(pasta, nome_seguro(nome))
                if iframe_desconhecido and "Unsupported URL" in msg:
                    pasta_vazia_remover(pasta)
                    self.rel.nao_suportado(
                        item, f"iframe de um site que o programa não reconhece ({urlsplit(url).netloc})",
                        detalhe=f"URL: {sem_query(url)}\nErro do yt-dlp: {msg}")
                    return
                if tentativa < len(esperas) and ERROS_TEMPORARIOS.search(msg):
                    log(f"   ⏳ servidor de vídeo recusou ({msg.splitlines()[-1][:100]}). "
                        f"Esperando {esperas[tentativa] // 60} min antes de tentar de novo...")
                    time.sleep(esperas[tentativa])
                    continue
                acao = f"vídeo {destino.name}"
                if eh_google and re.search(r"HTTP Error (401|403)|sign in|login", msg, re.I):
                    if self.op.cookies_google or self.op.cookies_navegador:
                        acao += (" — o Google recusou mesmo com login: a conta conectada não tem acesso a "
                                 "este arquivo. Rode com --login-google e entre com a conta da instituição")
                    else:
                        acao += (" — gravação no Google Drive com acesso restrito: rode o programa com "
                                 "--login-google uma vez para entrar na sua conta Google")
                self.rel.falha(item, acao, msg, url=url)
                return
        final = _video_existente(pasta, nome_seguro(nome))
        if final:
            self.rel.ok(item, f"vídeo {final.name}", destino=self._rel(final), url=url)
        else:
            self.rel.falha(item, f"vídeo {destino.name}", "yt-dlp terminou sem gerar o arquivo", url=url)
        if self.op.pausa_videos:
            time.sleep(self.op.pausa_videos)

    def _sessao_google(self) -> requests.Session:
        if self._google is None:
            s = requests.Session()
            s.headers["User-Agent"] = self.s.http.headers.get("User-Agent", "Mozilla/5.0")
            if self.op.cookies_google:
                jar = http.cookiejar.MozillaCookieJar(self.op.cookies_google)
                jar.load(ignore_discard=True, ignore_expires=True)
                s.cookies = jar
            elif self.op.cookies_navegador:
                from yt_dlp.cookies import extract_cookies_from_browser
                s.cookies = extract_cookies_from_browser(self.op.cookies_navegador)
            self._google = s
        return self._google

    def _baixar_drive(self, url, pasta: Path, nome: str, item):
        """Arquivo do Google Drive (gravações de aula). Usa o link de download do próprio Drive com o
        login do Google, porque o yt-dlp não consegue ler arquivos de acesso restrito. Retoma downloads
        interrompidos a partir do arquivo .part."""
        file_id = _id_drive(url)
        s = self._sessao_google()
        r = s.get(URL_DOWNLOAD_DRIVE, params={"id": file_id, "export": "download", "authuser": "0"},
                  stream=True, timeout=60)
        tipo = (r.headers.get("Content-Type") or "").lower()
        if "text/html" in tipo:
            pagina = r.text
            r.close()
            form = re.search(r'<form[^>]*action="([^"]+)"', pagina)
            if not form:
                titulo = re.search(r"<title>(.*?)</title>", pagina, re.S)
                sem_login = not (self.op.cookies_google or self.op.cookies_navegador)
                dica = ("rode o programa com --login-google uma vez para entrar na sua conta Google"
                        if sem_login else
                        "a conta Google conectada não conseguiu baixar este arquivo (sem acesso, ou o dono "
                        "bloqueou downloads); confira abrindo o link no navegador")
                self.rel.falha(item, f"Google Drive: {dica}",
                               f"o Drive devolveu uma página em vez do arquivo: "
                               f"{(titulo.group(1).strip() if titulo else '')[:120]}",
                               url=url, detalhe=re.sub(r"<[^>]+>", " ", pagina)[:800])
                return
            campos = dict(re.findall(r'<input[^>]*name="([^"]+)"[^>]*value="([^"]*)"', pagina))
            r = s.get(html_lib.unescape(form.group(1)), params=campos, stream=True, timeout=60)
            tipo = (r.headers.get("Content-Type") or "").lower()
        with r:
            if r.status_code != 200 or "text/html" in tipo:
                self.rel.falha(item, "Google Drive: download recusado",
                               f"HTTP {r.status_code}, tipo {tipo or '?'}", url=url)
                return
            nome_drive = nome_do_cabecalho(r.headers.get("Content-Disposition")) or ""
            ext = Path(nome_drive).suffix or mimetypes.guess_extension(tipo.split(";")[0]) or ".mp4"
            tamanho = int(r.headers.get("Content-Length") or 0)
            destino = pasta / f"{nome}{ext}"
            if _existe(destino):
                self.rel.existente(item, f"{destino.name} (já existia)", destino=self._rel(destino))
                return
            pasta.mkdir(parents=True, exist_ok=True)
            parcial = destino.with_name(destino.name + ".part")
            ja = parcial.stat().st_size if parcial.exists() else 0
            resposta = r
            if 0 < ja < tamanho:
                retomada = s.get(r.url, headers={"Range": f"bytes={ja}-"}, stream=True, timeout=60)
                if retomada.status_code == 206:
                    resposta = retomada
                    log(f"   ↻ retomando do {ja / 2**20:.0f} MB")
                else:
                    retomada.close()
                    ja = 0
            else:
                ja = 0
            log(f"   ⬇ {destino.name} ({tamanho / 2**20:.0f} MB)")
            try:
                with open(parcial, "ab" if ja else "wb") as f:
                    proximo = ja + 100 * 2**20
                    feito = ja
                    for bloco in resposta.iter_content(1 << 20):
                        f.write(bloco)
                        feito += len(bloco)
                        if feito >= proximo:
                            log(f"     {feito / 2**20:.0f}/{tamanho / 2**20:.0f} MB")
                            proximo += 100 * 2**20
            except Exception as e:  # noqa: BLE001
                self.rel.falha(item, f"Google Drive: {destino.name} interrompido (rode de novo para retomar)",
                               _resumo_erro(e), url=url)
                return
            finally:
                if resposta is not r:
                    resposta.close()
            if tamanho and parcial.stat().st_size != tamanho:
                self.rel.falha(item, f"Google Drive: {destino.name} incompleto (rode de novo para retomar)",
                               f"{parcial.stat().st_size} de {tamanho} bytes", url=url)
                return
            parcial.replace(destino)
            self.rel.ok(item, f"gravação {destino.name}", destino=self._rel(destino), url=url)

    # ================================================================
    # Arquivos auxiliares
    # ================================================================
    def _anotar_link(self, pasta: Path, texto, url, item):
        arquivo = pasta / "_links.md"
        linha = f"- [{texto.strip() or url}]({url})"
        if self.op.simular:
            self.rel.planejado(item, f"anotar link em _links.md: {texto[:60]}", url=url)
            return
        existente = arquivo.read_text(encoding="utf-8") if arquivo.exists() else "# Links externos\n\n"
        if url not in existente:
            pasta.mkdir(parents=True, exist_ok=True)
            arquivo.write_text(existente + linha + "\n", encoding="utf-8")
        self.rel.ok(item, f"link anotado em _links.md: {texto[:60]}", destino=self._rel(arquivo), url=url)

    def _salvar_texto(self, html, destino: Path, item, titulo):
        if _existe(destino):
            self.rel.existente(item, f"texto {destino.name} (já existia)", destino=self._rel(destino))
            return
        if self.op.simular:
            self.rel.planejado(item, f"texto {destino.name}", destino=self._rel(destino))
            return
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(
            f'<!doctype html><meta charset="utf-8"><title>{titulo}</title>\n{html}', encoding="utf-8"
        )
        self.rel.ok(item, f"texto {destino.name}", destino=self._rel(destino))

    def _eh_blackboard(self, url: str) -> bool:
        host = urlsplit(url).netloc.lower()
        return host == urlsplit(self.base).netloc.lower() or host.endswith(".blackboard.com")

    def _rel(self, caminho: Path) -> str:
        try:
            return str(caminho.relative_to(self.raiz))
        except ValueError:
            return str(caminho)


# ====================================================================
# Funções auxiliares
# ====================================================================
def _id_drive(url: str) -> str | None:
    """Id de um arquivo do Google Drive (/file/d/<id>/... ou ?id=<id>), ou None."""
    if not _eh_google(url):
        return None
    m = re.search(r"/file/d/([\w-]{10,})", url) or re.search(r"[?&]id=([\w-]{10,})", url)
    return m.group(1) if m else None


def _eh_google(url: str) -> bool:
    host = urlsplit(url).netloc.lower()
    return host in ("drive.google.com", "docs.google.com") or host.endswith(".googleusercontent.com")


def _eh_video(url: str) -> bool:
    partes = urlsplit(url)
    host = partes.netloc.lower()
    if host in ("drive.google.com", "docs.google.com") and "/file/d/" in partes.path:
        return True  # gravações de aula no Google Drive (o yt-dlp baixa se o link for público)
    return any(host == h or host.endswith("." + h) for h in HOSTS_VIDEO)


def _texto_visivel(html: str) -> str:
    """Texto do documento sem os nomes de arquivos incorporados (que não são conteúdo de leitura)."""
    if not html:
        return ""
    sopa = BeautifulSoup(html, "html.parser")
    for t in sopa.select("[data-bbfile], script, style"):
        t.decompose()
    return sopa.get_text(" ", strip=True)


def _bbfile(tag) -> dict:
    try:
        return json.loads(tag.get("data-bbfile") or "{}")
    except ValueError:
        return {}


def _existe(caminho: Path) -> bool:
    return caminho.exists() and caminho.stat().st_size > 0


def _video_existente(pasta: Path, nome: str) -> Path | None:
    if not pasta.exists():
        return None
    for arq in pasta.iterdir():
        if arq.stem == nome and arq.suffix.lower() in EXT_MIDIA and arq.stat().st_size > 0:
            return arq
    return None


def _limpar_parciais(pasta: Path, nome: str) -> None:
    if not pasta.exists():
        return
    for arq in pasta.iterdir():
        if arq.name.startswith(nome + ".") and (
            arq.name.endswith((".part", ".ytdl")) or re.search(r"\.f[\w-]+\.\w+$", arq.name) or ".part-Frag" in arq.name
        ):
            arq.unlink(missing_ok=True)


def pasta_vazia_remover(pasta: Path) -> None:
    try:
        pasta.rmdir()
    except OSError:
        pass


def _resumo_erro(e: Exception) -> str:
    tb = traceback.format_exception(type(e), e, e.__traceback__)
    return "".join(tb[-6:]).strip()


def _trecho_item(dado: dict) -> str:
    """Resumo do item para o relatório: tipo, campos e começo do corpo HTML."""
    copia = {k: v for k, v in dado.items() if k not in ("body", "description")}
    corpo = dado.get("body") or ""
    texto = json.dumps(copia, ensure_ascii=False, indent=1)[:1500]
    if corpo:
        texto += "\n--- corpo (início) ---\n" + corpo[:1500]
    return texto

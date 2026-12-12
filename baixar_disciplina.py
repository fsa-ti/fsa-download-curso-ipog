"""Baixa todo o conteúdo de uma disciplina do Blackboard Ultra, mantendo a estrutura de pastas.

Uso:
    python baixar_disciplina.py "<link da disciplina ou de uma aula>"

Exemplos:
    python baixar_disciplina.py "https://ipog.blackboard.com/ultra/courses/_23016_1/outline"
    python baixar_disciplina.py "<link>" --so-mapear
    python baixar_disciplina.py "<link>" --sem-videos

Ao final é gerado um relatório em <saída>/<disciplina>/_relatorios/. Se algo falhar,
envie esse arquivo ao Claude para o código ser corrigido.
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import urlsplit

from bbdl import __version__
from bbdl.baixador import Baixador, Opcoes, _resumo_erro
from bbdl.blackboard import Blackboard
from bbdl.google import login_google
from bbdl.relatorio import Item, Relatorio
from bbdl.sessao import Sessao
from bbdl.util import configurar_console, log, nome_seguro

# Caminhos curtos de propósito: o Windows tem limite de 260 caracteres por caminho.
PASTA_SAIDA_PADRAO = Path.home() / "Downloads" / "Blackboard"
PASTA_SESSAO = Path.home() / ".bbdl" / "sessao"  # cookies do login e perfil do navegador
ARQ_COOKIES_GOOGLE = PASTA_SESSAO / "google_cookies.txt"
ARQ_LINK = "_link-da-disciplina.txt"


def analisar_link(link: str) -> tuple[str, str, str | None]:
    """Devolve (endereço base, id do curso, id do conteúdo inicial ou None)."""
    p = urlsplit(link.strip())
    if not p.scheme or not p.netloc:
        raise SystemExit("Link inválido. Copie o endereço completo da barra do navegador.")
    m = re.search(r"/courses/(_\d+_\d+)(.*)", p.path)
    if not m:
        raise SystemExit("Não encontrei o id do curso no link (algo como /courses/_12345_1/).")
    resto = re.findall(r"_\d+_\d+", m.group(2))
    return f"https://{p.netloc}", m.group(1), (resto[-1] if resto else None)


def gravar_link(raiz: Path, base: str, curso_id: str) -> None:
    """Deixa na raiz da disciplina o link dela, para usar de novo depois."""
    raiz.mkdir(parents=True, exist_ok=True)
    (raiz / ARQ_LINK).write_text(f"{base}/ultra/courses/{curso_id}/outline\n", encoding="utf-8")


def ancestrais(bb: Blackboard, curso_id: str, dado: dict) -> list[dict]:
    """Pastas acima do conteúdo inicial, para ele cair no mesmo lugar de um download completo."""
    cadeia, atual = [], dado
    for _ in range(10):
        pai_id = atual.get("parentId")
        if not pai_id:
            break
        pai = bb.conteudo(curso_id, pai_id)
        if not pai or not pai.get("parentId"):  # a raiz do curso não vira pasta
            break
        cadeia.insert(0, pai)
        atual = pai
    return cadeia


def main() -> int:
    configurar_console()
    ap = argparse.ArgumentParser(description="Baixa o conteúdo de uma disciplina do Blackboard Ultra.")
    ap.add_argument("link", help="link da disciplina (outline) ou de uma pasta/aula dela")
    ap.add_argument("--saida", default=str(PASTA_SAIDA_PADRAO),
                    help=f"pasta onde salvar (padrão: {PASTA_SAIDA_PADRAO})")
    ap.add_argument("--so-mapear", action="store_true", help="só mapeia e gera o relatório, sem baixar")
    ap.add_argument("--sem-videos", action="store_true", help="baixa tudo menos os vídeos")
    ap.add_argument("--qualidade", type=int, default=1080, help="altura máxima do vídeo (padrão: 1080)")
    ap.add_argument("--pausa-videos", type=int, default=45,
                    help="segundos de pausa entre vídeos, para o Vimeo não bloquear (padrão: 45)")
    ap.add_argument("--ffmpeg", help="pasta do ffmpeg, se ele não estiver no PATH")
    ap.add_argument("--relogar", action="store_true", help="ignora a sessão salva e faz login de novo")
    ap.add_argument("--login-google", action="store_true",
                    help="abre o navegador para entrar na conta Google (gravações restritas do Drive)")
    ap.add_argument("--cookies-google", help="arquivo cookies.txt do Google exportado do seu navegador")
    ap.add_argument("--cookies-do-navegador", metavar="NAVEGADOR",
                    help="o yt-dlp lê os cookies do Google direto do navegador (ex.: firefox)")
    args = ap.parse_args()

    base, curso_id, conteudo_id = analisar_link(args.link)
    log(f"Baixador do Blackboard v{__version__}")
    log(f"Curso {curso_id}" + (f", a partir do conteúdo {conteudo_id}" if conteudo_id else " (completo)"))

    if not args.ffmpeg and not shutil.which("ffmpeg") and not args.sem_videos and not args.so_mapear:
        log("⚠️  ffmpeg não encontrado no PATH: vídeos com áudio separado podem falhar. Use --ffmpeg <pasta>.")

    sessao = Sessao(base, PASTA_SESSAO)
    sessao.entrar(args.link, forcar=args.relogar)
    bb = Blackboard(sessao)

    curso = bb.curso(curso_id)
    nome_curso = nome_seguro(curso.get("name") or curso.get("courseId") or curso_id)
    raiz = Path(args.saida).resolve() / nome_curso
    log(f"Disciplina: {curso.get('name')}\nSalvando em: {raiz}\n")
    gravar_link(raiz, base, curso_id)

    cookies_google = args.cookies_google

    def renovar_google() -> str:
        login_google(PASTA_SESSAO, ARQ_COOKIES_GOOGLE)
        return str(ARQ_COOKIES_GOOGLE)

    # Com cookies fornecidos pelo usuário, o programa não troca o login por conta própria.
    renovar = None if args.cookies_google or args.cookies_do_navegador else renovar_google
    if args.login_google:
        cookies_google = renovar_google()
    elif not cookies_google and ARQ_COOKIES_GOOGLE.exists():
        cookies_google = str(ARQ_COOKIES_GOOGLE)
        log("Usando o login do Google salvo para as gravações do Drive.")
    if cookies_google and not Path(cookies_google).exists():
        raise SystemExit(f"Arquivo de cookies do Google não encontrado: {cookies_google}")

    rel = Relatorio(pasta_saida=raiz, link_inicial=args.link)
    op = Opcoes(simular=args.so_mapear, sem_videos=args.sem_videos, qualidade=args.qualidade,
                pausa_videos=args.pausa_videos, ffmpeg=args.ffmpeg, cookies_google=cookies_google,
                renovar_google=renovar, cookies_navegador=args.cookies_do_navegador)
    baixador = Baixador(bb, curso_id, raiz, rel, op)

    try:
        if conteudo_id:
            dado = bb.conteudo(curso_id, conteudo_id)
            if not dado:
                raise SystemExit(f"Não consegui abrir o conteúdo {conteudo_id} pela API.")
            pasta, titulo_pai = raiz, curso.get("name") or nome_curso
            for anc in ancestrais(bb, curso_id, dado):
                pasta, titulo_pai = pasta / Baixador.nome_pasta(anc), anc.get("title") or titulo_pai
            baixador.processar(dado, pasta, titulo_pai)
        else:
            for filho in bb.filhos(curso_id):
                baixador.processar(filho, raiz, curso.get("name") or nome_curso)
    except KeyboardInterrupt:
        rel.interrompido = "interrompido pelo usuário (Ctrl+C)"
        log("\nInterrompido. Salvando o relatório do que foi feito até aqui...")
    except Exception as e:  # noqa: BLE001
        rel.interrompido = "erro geral"
        rel.falha(Item(id="-", titulo="(execução)", tipo="-", pasta="-"), "a execução parou por um erro",
                  _resumo_erro(e))

    arquivo = rel.salvar()
    cont = rel.contagem()
    log("\n================ RESUMO ================")
    log(f"Baixados agora:       {cont['ok']}")
    log(f"Já existiam:          {cont['existente']}")
    if args.so_mapear:
        log(f"Seriam baixados:      {cont['planejado']}")
    log(f"Ignorados:            {cont['ignorado']}")
    log(f"Avisos:               {cont['aviso']}")
    log(f"Não suportados:       {cont['nao_suportado']}")
    log(f"Falhas:               {cont['falha']}")
    log(f"\nRelatório: {arquivo}")
    if cont["falha"] or cont["nao_suportado"] or cont["aviso"]:
        log("Envie esse relatório ao Claude para melhorar o programa.")
    return 1 if cont["falha"] else 0


if __name__ == "__main__":
    sys.exit(main())

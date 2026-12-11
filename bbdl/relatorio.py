"""Relatório da execução: o que foi baixado, ignorado, e principalmente o que falhou.

O arquivo .md gerado é feito para ser enviado ao Claude para corrigir o código:
ele traz o tipo de cada item que deu problema, o erro e um trecho do conteúdo,
sempre sem tokens de acesso nem cookies.
"""
from __future__ import annotations

import json
import platform
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from . import __version__
from .util import higienizar, log

STATUS = {
    "falha": ("❌", "Falhas"),
    "nao_suportado": ("❓", "Tipos de conteúdo ainda não suportados"),
    "aviso": ("⚠️", "Avisos"),
    "ignorado": ("⏭️", "Ignorados"),
    "planejado": ("🗺️", "Seriam baixados (modo só mapear)"),
    "ok": ("✅", "Baixados"),
    "existente": ("✅", "Já existiam (pulados)"),
}
ORDEM = list(STATUS)


@dataclass
class Item:
    """Identifica o conteúdo do Blackboard que está sendo processado."""

    id: str
    titulo: str
    tipo: str
    pasta: str


@dataclass
class Registro:
    status: str
    titulo: str
    tipo: str
    id: str
    pasta: str
    acao: str
    url: str = ""
    destino: str = ""
    erro: str = ""
    detalhe: str = ""


@dataclass
class Relatorio:
    pasta_saida: Path
    link_inicial: str
    registros: list[Registro] = field(default_factory=list)
    mapa: list[str] = field(default_factory=list)
    inicio: datetime = field(default_factory=datetime.now)
    interrompido: str = ""

    def registrar(self, status, item: Item, acao, url="", destino=None, erro="", detalhe=""):
        reg = Registro(
            status=status,
            titulo=item.titulo,
            tipo=item.tipo,
            id=item.id,
            pasta=item.pasta,
            acao=acao,
            url=higienizar(url),
            destino=str(destino) if destino else "",
            erro=higienizar(erro)[:2000],
            detalhe=higienizar(detalhe)[:3000],
        )
        self.registros.append(reg)
        icone = STATUS.get(status, ("•",))[0]
        log(f"   {icone} {acao}" + (f" — {reg.erro.splitlines()[0][:160]}" if reg.erro else ""))

    def ok(self, item, acao, destino=None, url=""):
        self.registrar("ok", item, acao, url=url, destino=destino)

    def existente(self, item, acao, destino=None):
        self.registrar("existente", item, acao, destino=destino)

    def planejado(self, item, acao, url="", destino=None):
        self.registrar("planejado", item, acao, url=url, destino=destino)

    def ignorado(self, item, motivo, url=""):
        self.registrar("ignorado", item, motivo, url=url)

    def aviso(self, item, acao, url="", detalhe=""):
        self.registrar("aviso", item, acao, url=url, detalhe=detalhe)

    def falha(self, item, acao, erro, url="", detalhe=""):
        self.registrar("falha", item, acao, url=url, erro=erro, detalhe=detalhe)

    def nao_suportado(self, item, acao, detalhe=""):
        self.registrar("nao_suportado", item, acao, detalhe=detalhe)

    # ---------- saída ----------
    def salvar(self) -> Path:
        pasta = self.pasta_saida / "_relatorios"
        pasta.mkdir(parents=True, exist_ok=True)
        carimbo = self.inicio.strftime("%Y%m%d-%H%M%S")
        arq_md = pasta / f"relatorio-{carimbo}.md"
        arq_json = pasta / f"relatorio-{carimbo}.json"
        arq_mapa = pasta / f"mapa-{carimbo}.md"

        arq_json.write_text(
            json.dumps(
                {"versao": __version__, "link_inicial": higienizar(self.link_inicial),
                 "inicio": self.inicio.isoformat(), "interrompido": self.interrompido,
                 "registros": [asdict(r) for r in self.registros]},
                ensure_ascii=False, indent=2,
            ),
            encoding="utf-8",
        )
        arq_mapa.write_text("# Mapa do conteúdo\n\n" + "\n".join(self.mapa) + "\n", encoding="utf-8")
        arq_md.write_text(self._markdown(), encoding="utf-8")
        return arq_md

    def contagem(self) -> Counter:
        return Counter(r.status for r in self.registros)

    def _markdown(self) -> str:
        try:
            import yt_dlp
            v_ytdlp = yt_dlp.version.__version__
        except Exception:  # noqa: BLE001
            v_ytdlp = "não instalado"
        cont = self.contagem()
        problemas = cont["falha"] + cont["nao_suportado"] + cont["aviso"]

        linhas = [
            "# Relatório do baixador do Blackboard",
            "",
            "> **Para melhorar o programa:** envie este arquivo ao Claude e peça para corrigir "
            "as falhas e os tipos não suportados. Ele não contém senhas, cookies nem tokens de acesso.",
            "",
            f"- Versão do programa: `{__version__}`",
            f"- Data: {self.inicio:%d/%m/%Y %H:%M} · duração: {str(datetime.now() - self.inicio).split('.')[0]}",
            f"- Link inicial: `{higienizar(self.link_inicial)}`",
            f"- Python {sys.version.split()[0]} · yt-dlp {v_ytdlp} · {platform.platform()}",
        ]
        if self.interrompido:
            linhas.append(f"- **Execução interrompida:** {higienizar(self.interrompido)}")
        linhas += ["", "## Resumo", "", "| Situação | Quantidade |", "|---|---|"]
        for st in ORDEM:
            if cont[st]:
                icone, nome = STATUS[st]
                linhas.append(f"| {icone} {nome} | {cont[st]} |")
        linhas.append("")
        linhas.append(
            f"**{problemas} item(ns) precisam de atenção.**" if problemas else "**Nenhum problema encontrado.**"
        )

        for st in ("falha", "nao_suportado", "aviso"):
            regs = [r for r in self.registros if r.status == st]
            if not regs:
                continue
            icone, nome = STATUS[st]
            linhas += ["", f"## {icone} {nome} ({len(regs)})", ""]
            for i, r in enumerate(regs, 1):
                linhas += [
                    f"### {i}. {r.titulo}",
                    "",
                    f"- Tipo no Blackboard: `{r.tipo}` · id: `{r.id}`",
                    f"- Pasta: `{r.pasta}`",
                    f"- Ação: {r.acao}",
                ]
                if r.url:
                    linhas.append(f"- URL: `{r.url}`")
                if r.erro:
                    linhas += ["- Erro:", "", "```text", r.erro, "```"]
                if r.detalhe:
                    linhas += ["- Detalhe:", "", "```text", r.detalhe, "```"]
                linhas.append("")

        for st in ("ignorado", "planejado", "ok", "existente"):
            regs = [r for r in self.registros if r.status == st]
            if not regs:
                continue
            icone, nome = STATUS[st]
            linhas += ["", f"## {icone} {nome} ({len(regs)})", "", "| Pasta | Item | Tipo | Ação |", "|---|---|---|---|"]
            for r in regs:
                linhas.append(f"| {r.pasta} | {r.titulo} | `{r.tipo}` | {r.acao} |")
        return "\n".join(linhas) + "\n"

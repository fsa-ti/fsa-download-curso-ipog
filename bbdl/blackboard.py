"""Acesso à API REST pública do Blackboard Learn (a mesma que a página do curso usa)."""
from __future__ import annotations

import time

from .sessao import Sessao, SessaoExpirada

API = "/learn/api/public"


class Blackboard:
    def __init__(self, sessao: Sessao, pausa_api: float = 0.15):
        self.s = sessao
        self.base = sessao.base
        self.pausa_api = pausa_api

    def _json(self, caminho: str) -> dict | None:
        url = caminho if caminho.startswith("http") else self.base + caminho
        for tentativa in range(2):
            try:
                r = self.s.get(url)
            except SessaoExpirada:
                if tentativa:
                    raise
                self.s.relogar()
                continue
            time.sleep(self.pausa_api)
            # 400: o Blackboard responde assim ao pedir anexos de um documento que não tem
            # anexos (em vez de lista vazia). 403/404: item sem acesso ou inexistente.
            if r.status_code in (400, 403, 404):
                return None
            r.raise_for_status()
            return r.json()
        return None

    def _paginar(self, caminho: str):
        while caminho:
            dados = self._json(caminho) or {}
            yield from dados.get("results", [])
            caminho = (dados.get("paging") or {}).get("nextPage")

    def curso(self, curso_id: str) -> dict:
        for versao in ("v3", "v2", "v1"):
            dados = self._json(f"{API}/{versao}/courses/{curso_id}")
            if dados:
                return dados
        return {"id": curso_id, "name": curso_id}

    def conteudo(self, curso_id: str, conteudo_id: str) -> dict | None:
        return self._json(f"{API}/v1/courses/{curso_id}/contents/{conteudo_id}")

    def filhos(self, curso_id: str, conteudo_id: str | None = None) -> list[dict]:
        caminho = f"{API}/v1/courses/{curso_id}/contents"
        if conteudo_id:
            caminho += f"/{conteudo_id}/children"
        return list(self._paginar(caminho + "?limit=200"))

    def anexos(self, curso_id: str, conteudo_id: str) -> list[dict]:
        return list(self._paginar(f"{API}/v1/courses/{curso_id}/contents/{conteudo_id}/attachments"))

    def url_anexo(self, curso_id: str, conteudo_id: str, anexo_id: str) -> str:
        return f"{self.base}{API}/v1/courses/{curso_id}/contents/{conteudo_id}/attachments/{anexo_id}/download"

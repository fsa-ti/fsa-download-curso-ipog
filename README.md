# Baixador de disciplinas do Blackboard

Você passa o link de uma disciplina (ou de uma unidade/aula) do Blackboard Ultra e o programa:

1. mapeia todo o conteúdo pela mesma API que a página do curso usa;
2. recria a estrutura de pastas do curso (unidades → aulas), na ordem em que aparecem;
3. baixa PDFs, slides (PPTX), documentos, áudios, vídeos (Vimeo, Zoom, Google Drive, YouTube e outros que o yt-dlp suporta)
   e páginas de texto; links externos vão para um arquivo `_links.md` em cada pasta;
4. gera um **relatório** com tudo que foi baixado, ignorado ou que **falhou**, para você enviar ao Claude
   e o código ser melhorado.

É para uso pessoal, nos cursos em que você está matriculado.

## Instalação (uma vez só)

Precisa de Python 3.10 ou mais novo e do ffmpeg no PATH (ele junta o áudio e o vídeo).

> No Windows, crie o ambiente Python num **caminho curto**: com caminhos longos o Windows não consegue
> carregar um componente do Playwright (erro "O nome do arquivo ou a extensão é muito grande").

```powershell
python -m venv $env:USERPROFILE\.venvs\bbdl
```

```powershell
& $env:USERPROFILE\.venvs\bbdl\Scripts\python.exe -m pip install -r requirements.txt
```

O login usa o Chrome ou o Edge já instalados. Se não houver nenhum dos dois, instale o navegador do Playwright:

```powershell
& $env:USERPROFILE\.venvs\bbdl\Scripts\python.exe -m playwright install chromium
```

## Uso

Na pasta do projeto:

```powershell
& $env:USERPROFILE\.venvs\bbdl\Scripts\python.exe baixar_disciplina.py "https://ipog.blackboard.com/ultra/courses/_23016_1/outline"
```

- **Primeira vez:** abre uma janela do navegador. Faça o login no Blackboard nela; o programa percebe sozinho
  e continua. A sessão fica salva em `~/.bbdl/sessao` e as próximas execuções não pedem login enquanto ela valer.
- **Saída:** `Downloads\Blackboard\<nome da disciplina>\` (mude com `--saida`).
- **Link da disciplina:** fica em `_link-da-disciplina.txt`, na raiz da pasta de cada disciplina.
- **Pode rodar de novo** quantas vezes quiser: o que já foi baixado é pulado. É assim que se completa
  um download interrompido ou que teve falhas.

### Opções

| Opção | Para quê |
|---|---|
| `--so-mapear` | Só mapeia e gera o relatório, sem baixar nada. Bom para testar uma disciplina nova. |
| `--sem-videos` | Baixa tudo menos os vídeos. |
| `--qualidade 720` | Altura máxima dos vídeos (padrão 1080). |
| `--pausa-videos 45` | Segundos de pausa entre vídeos (padrão 45). Aumente se o Vimeo bloquear. |
| `--ffmpeg <pasta>` | Pasta do ffmpeg, se ele não estiver no PATH. |
| `--relogar` | Ignora a sessão salva e pede login de novo. |
| `--login-google` | Abre o navegador para entrar na conta Google (gravações restritas do Drive). Só é preciso na primeira vez ou para trocar de conta. |
| `--cookies-google <arquivo>` | Alternativa ao anterior: um `cookies.txt` do Google exportado do seu navegador. |
| `--cookies-do-navegador firefox` | Alternativa: o yt-dlp lê os cookies do Google direto do navegador. |

### Gravações no Google Drive

Gravações de aulas ao vivo costumam estar no Google Drive com acesso só para contas da instituição. Sem login,
elas aparecem no relatório como falha "acesso restrito". Para baixá-las, rode uma vez com `--login-google` e
entre com a conta Google que tem acesso (normalmente a da instituição) na janela que abrir. Os cookies ficam em
`~/.bbdl/sessao/google_cookies.txt` e são usados automaticamente nas próximas execuções.

O Google encerra essa sessão depois de algumas horas. Quando isso acontece, o programa abre o navegador sozinho no
meio da execução: se a conta ainda estiver conectada, a janela fecha em segundos; senão, faça o login nela.
Com `--cookies-google` ou `--cookies-do-navegador` essa renovação não acontece: exporte os cookies de novo.

Se o Google recusar o login nessa janela ("este navegador pode não ser seguro"), exporte os cookies do
`drive.google.com` do seu navegador com uma extensão de "cookies.txt" e use `--cookies-google <arquivo>`.

O arquivo de cookies dá acesso à sua conta Google: não compartilhe e apague `~/.bbdl` quando não precisar mais.

Também funciona com o link de uma unidade ou aula: só aquela parte é baixada, mas no mesmo lugar em que
ficaria num download completo.

### Gravações no Zoom e materiais do Deduca

- **Zoom:** links de gravação (`zoom.us/rec/...`) são baixados sem login. Os que exigem senha viram falha no relatório.
- **Deduca** (`api-dstore.deduca.com.br`): e-books em PDF e videoaulas são baixados. Os e-books *interativos* só
  funcionam no navegador, então ficam anotados em `_links.md`.

## Relatório e melhoria contínua

Ao final, ficam em `<disciplina>\_relatorios\`:

- `relatorio-<data>.md`: **é este que você envia ao Claude.** Tem um resumo, e para cada falha, aviso ou tipo não
  suportado traz o tipo do item no Blackboard, o erro e um trecho do conteúdo. Tokens de acesso e cookies são
  removidos antes de gravar.
- `relatorio-<data>.json`: os mesmos dados, em formato estruturado.
- `mapa-<data>.md`: a árvore completa do curso, com o tipo de cada item.

O que cada situação significa:

| Situação | Significado |
|---|---|
| ❌ Falha | O programa sabia o que fazer, mas não conseguiu (erro de rede, bloqueio, arquivo recusado). |
| ❓ Não suportado | Tipo de conteúdo que o programa ainda não conhece. Mande o relatório para ensinarmos. |
| ⚠️ Aviso | Algo foi tratado, mas pode estar incompleto (ex.: página sem mídia reconhecida, ferramenta LTI). |
| ⏭️ Ignorado | De propósito: provas, fóruns, atalhos — não há arquivo para baixar. |

## Bloqueio do Vimeo

Muitos vídeos seguidos podem fazer o Vimeo recusar temporariamente os pedidos (HTTP 500/429). O programa espera
5, 15 e 30 minutos e tenta de novo antes de registrar a falha. Se ainda assim falhar, rode de novo mais tarde:
os vídeos já baixados são pulados.

## Onde mexer no código

| Arquivo | Responsabilidade |
|---|---|
| `baixar_disciplina.py` | Linha de comando, leitura do link, fluxo geral. |
| `bbdl/sessao.py` | Login no navegador e sessão HTTP com os cookies. |
| `bbdl/google.py` | Login no Google, teste e renovação da sessão (gravações do Drive). |
| `bbdl/blackboard.py` | Chamadas à API REST do Blackboard. |
| `bbdl/baixador.py` | Tipos de conteúdo (`processar`), HTML dos documentos (`_processar_html`) e downloads. |
| `bbdl/relatorio.py` | Relatório `.md`/`.json` e o mapa do curso. |
| `bbdl/util.py` | Nomes de arquivo seguros e remoção de tokens dos textos do relatório. |

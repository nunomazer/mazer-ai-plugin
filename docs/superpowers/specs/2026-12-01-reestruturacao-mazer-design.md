# Reestruturação do plugin antes da divulgação — design

Data: 2026-12-01. Estado: aprovado.

## Intenção

O repositório será divulgado. Hoje ele é um marketplace com um único plugin, `mazer-core`, em `plugins/mazer-core/`. O sufixo `core` e a pasta `plugins/` supõem uma família de plugins que não existe. Trocar o nome de um plugin quebra as instalações existentes, então a troca custa menos antes da divulgação.

## Objetivos

- Um plugin chamado `mazer`, numa pasta `mazer/` na raiz do repositório.
- Uma única fonte para cada skill: sem a pasta `commands/` e sem o espelhamento de comandos em skills.
- Nomes que funcionem da mesma forma no Claude Code e no Antigravity.
- `mazer-po` passa a se chamar `mazer-product-owner`.

## Fora do escopo

- Mudar o comportamento de qualquer skill, agente ou hook além do nome e do frontmatter.
- Renomear o marketplace (`mazer-ai-plugin`) ou a pasta de dados `~/.local/share/mazer-ai-plugin/`.
- Mudar a pasta `personas/` de nome.

## Restrições

- Suporte aos dois programas: Claude Code (marketplace, `.claude-plugin/plugin.json`, `hooks/hooks.json`) e Antigravity (`plugin.json` e `hooks.json` na raiz do plugin, instalados por link simbólico com `tools/install-antigravity.sh`).
- Repositório público: rodar `tools/check-public-terms.sh` antes de cada commit com exemplos ou documentação.
- O Claude Code dá namespace com o nome do plugin a skills e agentes (`/plugin:skill`, `plugin:agente`). O nome curto `/skill` também funciona quando nenhum outro comando usa o mesmo nome.
- O Antigravity chama uma skill como `/<skill-name>` e não documenta namespace nem colisão entre plugins.
- Fontes: code.claude.com/docs/en/skills.md, code.claude.com/docs/en/plugins/manifest-reference.md, code.claude.com/docs/en/plugins/host-marketplace.md, antigravity.google/docs/cli/plugins.

## Abordagens consideradas

- **A. O repositório inteiro como plugin** (`"source": "./"`). Estrutura mais rasa. Descartada: `CLAUDE.md`, `GEMINI.md` e `tools/` iriam para a cópia instalada, o `GEMINI.md` na raiz pode virar contexto do Antigravity em todos os workspaces, e a documentação do Claude Code cita o plugin na raiz do marketplace só de passagem.
- **B. Uma pasta `mazer/` na raiz** (`"source": "./mazer"`). Escolhida: é o formato documentado, separa o que é desenvolvimento do que é instalado, e o instalador do Antigravity continua apontando para uma pasta.
- **C. Manter `plugins/` com `plugins/mazer/`.** Descartada: preserva a hierarquia de família que deixou de existir.

## Decisões

### Estrutura

```text
mazer-ai-plugin/
├── .claude-plugin/marketplace.json   # plugin "mazer", source "./mazer", renames {"mazer-core": "mazer"}
├── mazer/
│   ├── .claude-plugin/plugin.json    # name: mazer, version 2.0.0
│   ├── plugin.json                   # Antigravity
│   ├── hooks.json                    # Antigravity
│   ├── hooks/  skills/  agents/  personas/  scripts/  video/  tests/
├── tools/
├── docs/
└── README.md  CLAUDE.md  GEMINI.md  LICENSE
```

### Nome do plugin e migração

- `mazer-core` passa a `mazer`, versão 2.0.0 (mudança incompatível).
- `marketplace.json` recebe `"renames": {"mazer-core": "mazer"}`. O Claude Code reescreve as chaves antigas de `enabledPlugins` e `pluginConfigs`; quem já instalou roda `claude plugin install mazer@mazer-ai-plugin` uma vez.
- No Antigravity não existe `renames`: o README descreve a remoção do link antigo (`--uninstall-global mazer-core`) e a instalação nova.

### Comandos e skills

- A pasta `commands/` sai. `skills/<nome>/SKILL.md` passa a ser a única fonte de cada skill.
- O frontmatter de cada skill chamada pelo usuário recebe o `argument-hint` que estava no comando.
- `disable-model-invocation: true` em todas as skills chamadas pelo usuário, exceto `mazer-explain`, cuja descrição foi escrita para o modelo acioná-la sozinho.
- O `tools/sync-personas-conduct.sh` perde a fase que copiava comandos para skills; a sincronização dos blocos entre marcadores continua.

### Nomes

- Skills chamadas pelo usuário e agentes mantêm o prefixo `mazer-`: o mesmo nome funciona nos dois programas, e no Antigravity o prefixo é a única proteção contra colisão. No Claude Code o menu mostra `mazer:mazer-engineer`; o nome curto `/mazer-engineer` continua funcionando.
- Skills acionadas só pelo modelo (`git-discipline`, `writing-php-comments`) continuam sem prefixo.
- `mazer-po` passa a `mazer-product-owner`. O conteúdo é trabalho de PO/analista de negócio (discovery, priorização, user stories, spikes), e o nome segue o padrão de papel das outras skills.
- `personas/po-toolkit.md` passa a `personas/product-owner-toolkit.md`.

### Referências

- Os caminhos reserva `${CLAUDE_PLUGIN_ROOT:-$HOME/.gemini/config/plugins/mazer-core}` passam a terminar em `/mazer`.
- O nome padrão em `tools/install-antigravity.sh` passa a `mazer`, e o script passa a ler a pasta do plugin na raiz.
- As menções ao comando inexistente `/mazer-allow-git` saem de `personas/_git-policy.md` e dos arquivos sincronizados a partir dele.
- READMEs, `CLAUDE.md`, `GEMINI.md`, testes e fixtures acompanham os novos caminhos e nomes. A convenção do `CLAUDE.md` passa a dizer "skills chamadas pelo usuário e agentes levam o prefixo `mazer-`".

## Riscos a conferir na execução

- O espelhamento atual grava só `name` e `description` no frontmatter das skills. Conferido em 2026-12-01 numa cópia temporária: `agy plugin validate` aceita `argument-hint`, `allowed-tools` e `disable-model-invocation` sem aviso, e o Claude Code também. Nenhuma etapa de geração é necessária.
- Fora do escopo, registrado para depois: no Antigravity, os dois agentes não carregam (`tools` em texto em vez de lista, e `model: sonnet` não é aceito), e o corpo de `mazer-code-reviewer`, `mazer-engineer`, `mazer-explain` e `mazer-po` passa de 24000 bytes, o limite que o Antigravity carrega.
- `claude plugin validate` e uma instalação a partir do marketplace local confirmam que o Claude Code carrega o plugin renomeado e que cada skill aparece uma vez.

## Verificação

- Testes Python (`mazer/tests/`), testes dos hooks (`mazer/hooks/tests/`) e de `tools/tests/`.
- `tools/check-public-terms.sh`.
- `claude plugin validate` no marketplace e no plugin.
- Agente `plugin-dev:plugin-validator` sobre `mazer/`.
- Nenhuma ocorrência de `mazer-core` ou `plugins/mazer-core` fora do `renames`, do histórico de versões e deste documento.

## Deixado para quem executa

- Ordem dos commits e divisão em passos.
- Texto exato das seções de migração nos READMEs.

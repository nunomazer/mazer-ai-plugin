# Reestruturação mazer-core → mazer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Transformar o plugin `mazer-core` em `plugins/mazer-core/` no plugin `mazer` em `mazer/`, com as skills como fonte única, `mazer-po` renomeada para `mazer-product-owner` e a migração das instalações existentes.

**Architecture:** O marketplace continua na raiz (`.claude-plugin/marketplace.json`) e aponta para `./mazer`. O plugin mantém os dois manifestos (Claude Code e Antigravity). A pasta `commands/` sai; os blocos compartilhados de `personas/` continuam sendo inlinados por `tools/sync-personas-conduct.sh` nas skills e nos agentes.

**Tech Stack:** Markdown com frontmatter YAML, JSON, Bash, Python 3 (`unittest`), CLIs `claude plugin validate` e `agy plugin validate`.

**Spec:** `docs/superpowers/specs/2026-12-01-reestruturacao-mazer-design.md`

## Global Constraints

- Nome do plugin: `mazer`. Versão: `2.0.0`, nos dois manifestos.
- Nome do marketplace continua `mazer-ai-plugin`. Pasta de dados `~/.local/share/mazer-ai-plugin/` não muda.
- `marketplace.json`: `"plugins": [{ "name": "mazer", "source": "./mazer" }]` e `"renames": { "mazer-core": "mazer" }`.
- Skills chamadas pelo usuário e agentes mantêm o prefixo `mazer-`. Skills acionadas só pelo modelo (`git-discipline`, `writing-php-comments`) não têm prefixo.
- `disable-model-invocation: true` em todas as skills chamadas pelo usuário, exceto `mazer-explain`.
- Ordem dos campos no frontmatter de uma skill chamada pelo usuário: `name`, `description`, `argument-hint`, `allowed-tools` (quando houver), `disable-model-invocation` (quando houver).
- Nenhum passo escreve em `~/.claude`, `~/.gemini` ou `$CLAUDE_CONFIG_DIR` do usuário. Testes e verificações usam pastas temporárias no scratchpad e `GEMINI_CONFIG_DIR` / `CLAUDE_CONFIG_DIR` apontando para elas.
- Commits: prefixo convencional com escopo `mazer` (`refactor(mazer):`, `feat(mazer):`, `docs:`), descrição em pt-BR, terceira pessoa, presente. Sem `Co-Authored-By`, "Generated with", emoji de robô, `Claude-Session:` ou link de sessão. Nunca `git push`.
- Rodar `tools/check-public-terms.sh` antes de cada commit que mexe em documentação ou exemplos.
- Depois de editar um arquivo de `personas/` ou uma skill com marcadores, rodar `tools/sync-personas-conduct.sh`; a saída final tem `Updated: 0` numa segunda execução.
- Ocorrências permitidas de `mazer-core` ao final: o campo `renames` do `marketplace.json`, a seção de migração dos READMEs, o `CHANGELOG` se existir, e os arquivos em `docs/superpowers/`.

## Review Focus

- Usuário do Claude Code com `mazer-core@mazer-ai-plugin` instalado atualiza o marketplace: espera ver `enabledPlugins` reescrito para `mazer@mazer-ai-plugin` e o plugin funcionando depois de um `claude plugin install mazer@mazer-ai-plugin`. Coberto pela Task 7, passo de migração.
- Usuário do Antigravity com o link antigo `~/.gemini/config/plugins/mazer-core` roda `--global`: espera o link antigo removido com aviso e o novo criado, sem skills em dobro. Coberto pela Task 2.
- Skill que manda o modelo chamar outra skill (`Invoke /mazer-explain` no `mazer-engineer` e no `mazer-code-reviewer`): a skill chamada não pode ter `disable-model-invocation`. Coberto pela Task 3, `test_skills_invoked_by_other_skills_stay_model_invocable`.
- Nome antigo esquecido em texto lido pelo modelo (`plugins/mazer-core`, `mazer-core:`, `mazer-po`, `po-toolkit`): o modelo mandaria rodar um caminho ou comando que não existe. Coberto por `test_no_legacy_names` (Tasks 1 e 4).
- Usuário que segue o README antigo e roda `--workspace <dir> mazer-core`: espera instalação do `mazer`, não erro. Coberto pela Task 2.

---

### Task 1: Mover o plugin para `mazer/` e renomear para `mazer` 2.0.0

**Files:**
- Move: `plugins/mazer-core/` → `mazer/` (e remover `plugins/` vazio)
- Modify: `.claude-plugin/marketplace.json`, `mazer/.claude-plugin/plugin.json`, `mazer/plugin.json`
- Modify: `tools/sync-personas-conduct.sh` (só o caminho da pasta do plugin)
- Modify: todo arquivo rastreado que cita `plugins/mazer-core`, `mazer-core:`, `[mazer-core/` ou `plugins/mazer-core}` (skills, comandos, agentes, personas, hooks, testes, fixtures, READMEs, `CLAUDE.md`, `GEMINI.md`), exceto `docs/superpowers/`
- Create: `mazer/tests/test_plugin_layout.py`
- Modify: `mazer/tests/test_rules_language.py` (teste de versão)

**Interfaces:**
- Produces: `mazer/tests/test_plugin_layout.py` com `PLUGIN_DIR = Path(__file__).resolve().parent.parent`, `REPO_ROOT = PLUGIN_DIR.parent`, e a função `model_facing_files() -> list[Path]` (todos os `.md`, `.sh`, `.py`, `.json` sob `PLUGIN_DIR`, exceto `tests/`, `video/` e `README.md`; os READMEs são para pessoas e têm a seção de migração, conferida na Task 6). As Tasks 3, 4 e 5 acrescentam testes a este arquivo.
- Produces: em `tools/sync-personas-conduct.sh`, a variável `PLUGIN_DIR="$REPO_ROOT/mazer"` no lugar de `PLUGINS`.

- [ ] **Step 1: Escrever o teste que falha**

Em `plugins/mazer-core/tests/test_plugin_layout.py` (vai junto no `git mv`), classe `TestPluginLayout`:
- `test_plugin_lives_in_mazer_folder`: `PLUGIN_DIR.name == "mazer"` e `not (REPO_ROOT / "plugins").exists()`.
- `test_manifests_name_and_version`: nos dois manifestos (`.claude-plugin/plugin.json`, `plugin.json`), `name == "mazer"` e `version == "2.0.0"`.
- `test_marketplace_entry_and_rename`: `marketplace.json` tem `plugins == [{"name": "mazer", "source": "./mazer"}]` e `renames == {"mazer-core": "mazer"}`.
- `test_no_legacy_names`: nenhum arquivo de `model_facing_files()` contém `mazer-core`.

E em `test_rules_language.py`, renomear `test_version_is_1_2_3` para `test_version_is_2_0_0`, esperando `"2.0.0"`.

- [ ] **Step 2: Rodar e ver falhar**

Run: `python3 -m unittest discover -s plugins/mazer-core/tests -p 'test_plugin_layout.py' -v`
Expected: FAIL nos quatro testes.

- [ ] **Step 3: Mover e renomear**

1. `git mv plugins/mazer-core mazer` e `rmdir plugins`.
2. Nos manifestos, `name: "mazer"`, `version: "2.0.0"`. No `marketplace.json`, a entrada e o `renames` das Global Constraints; a descrição passa a dizer "with the mazer plugin".
3. Substituições, nesta ordem, em todos os arquivos rastreados fora de `docs/superpowers/`:
   - `/mazer-core:` → `/mazer:`
   - `plugins/mazer-core}` → `plugins/mazer}` (o caminho reserva `${CLAUDE_PLUGIN_ROOT:-$HOME/.gemini/config/plugins/mazer-core}`)
   - `plugins/mazer-core/` → `mazer/`
   - `[mazer-core/git-discipline]` → `[mazer/git-discipline]`
   - `mazer-core@mazer-ai-plugin` → `mazer@mazer-ai-plugin`
4. As ocorrências restantes de `mazer-core` em prosa (READMEs, `CLAUDE.md`, `GEMINI.md`, corpo das skills) passam a `mazer`, uma a uma, lendo o contexto. O `tools/install-antigravity.sh` fica para a Task 2.
5. Em `tools/sync-personas-conduct.sh`, `PLUGINS="$REPO_ROOT/plugins"` vira `PLUGIN_DIR="$REPO_ROOT/mazer"`; a fase 1 itera só sobre `PLUGIN_DIR`, e o `find` da fase 2 parte de `PLUGIN_DIR`.

- [ ] **Step 4: Sincronizar e rodar os testes**

Run: `tools/sync-personas-conduct.sh | tail -1` duas vezes.
Expected: na segunda, `Updated: 0`.

Run: `python3 -m unittest discover -s mazer/tests -p 'test_*.py' 2>&1 | grep -E '^(Ran|OK|FAILED)'`
Expected: `OK`, com 1079 testes ou mais.

Run: `bash mazer/hooks/tests/test-check-git-discipline.sh | tail -1; bash mazer/hooks/tests/test-git-discipline-antigravity.sh | tail -1`
Expected: `Results: 30 passed, 0 failed` e `Results: 24 passed, 0 failed`.

Run: `claude plugin validate . && claude plugin validate mazer | grep -c 'mazer:'`
Expected: `✔ Validation passed` nas duas; os componentes listados com prefixo `mazer:`.

- [ ] **Step 5: Commit**

```bash
tools/check-public-terms.sh
git add -A .claude-plugin mazer plugins tools README.md CLAUDE.md GEMINI.md
git commit -m "refactor(mazer): move o plugin para mazer/ e renomeia mazer-core para mazer na versão 2.0.0"
```

---

### Task 2: Instalador do Antigravity para o plugin único

**Files:**
- Modify: `tools/install-antigravity.sh`
- Create: `tools/tests/test-install-antigravity.sh` (mesmo estilo e mesma linha `Results: N passed, M failed` de `tools/tests/test-check-public-terms.sh`)

**Interfaces:**
- Consumes: plugin em `$REPO_ROOT/mazer` (Task 1).
- Produces: CLI `install-antigravity.sh --global [name] | --workspace <dir> [name] | --list | --uninstall-global [name] | --help`. `name` opcional aceita `mazer` ou `mazer-core` (tratado como `mazer`); outro valor sai com código 1. `--uninstall-global` aceita qualquer nome e o padrão é `mazer`.

- [ ] **Step 1: Escrever os testes que falham**

Cada teste roda o script com `GEMINI_CONFIG_DIR` numa pasta nova do scratchpad:
- `global_creates_mazer_link`: `--global` cria `$G/config/plugins/mazer` → `$REPO_ROOT/mazer`; exit 0.
- `global_removes_legacy_link`: com `$G/config/plugins/mazer-core` → `$REPO_ROOT/plugins/mazer-core` (link quebrado), `--global` remove o link antigo, imprime uma linha com `mazer-core` e `renamed to mazer`, e cria o novo.
- `global_keeps_foreign_legacy_link`: com `mazer-core` apontando para outra pasta, o link fica e a saída traz um aviso com o caminho do link.
- `global_accepts_legacy_name_argument`: `--global mazer-core` cria o link `mazer`.
- `global_rejects_unknown_name`: `--global outro` sai com 1.
- `workspace_creates_link_and_accepts_legacy_name`: `--workspace <dir> mazer-core` cria `<dir>/.agents/plugins/mazer` → `$REPO_ROOT/mazer`.
- `uninstall_global_removes_named_link`: depois de `--global`, `--uninstall-global` remove `mazer`; `--uninstall-global mazer-core` remove um link antigo.
- `list_shows_mazer_status`: `--list` depois de `--global` mostra `mazer` com `Active (linked)`.

- [ ] **Step 2: Rodar e ver falhar**

Run: `bash tools/tests/test-install-antigravity.sh | tail -1`
Expected: `Results: 0 passed, 8 failed` ou próximo disso (o script atual procura `plugins/`).

- [ ] **Step 3: Reescrever o script**

`PLUGIN_SRC="$REPO_ROOT/mazer"`, `PLUGIN_NAME="mazer"`, `LEGACY_NAME="mazer-core"`, `LEGACY_SRC="$REPO_ROOT/plugins/mazer-core"`. Uma função `remove_legacy_link <plugins-dir>` faz a limpeza do link antigo usada por `--global` e `--workspace`. O `--help` documenta a migração em uma linha.

- [ ] **Step 4: Rodar e ver passar**

Run: `bash tools/tests/test-install-antigravity.sh | tail -1`
Expected: `Results: 8 passed, 0 failed`.

- [ ] **Step 5: Commit**

```bash
git add tools/install-antigravity.sh tools/tests/test-install-antigravity.sh
git commit -m "feat(mazer): passa o instalador do Antigravity a instalar o plugin mazer e a remover o link antigo do mazer-core"
```

---

### Task 3: Skills como fonte única, sem `commands/`

**Files:**
- Modify: frontmatter de `mazer/skills/{mazer-code-reviewer,mazer-engineer,mazer-explain,mazer-language-review,mazer-po,mazer-review-comments,mazer-verify-git-config}/SKILL.md`
- Delete: `mazer/commands/`
- Modify: `tools/sync-personas-conduct.sh` (remove a fase 1)
- Modify: `mazer/personas/_base-conduct.md` e qualquer comentário em `personas/` que cite `commands/` (passa a citar `skills/*/SKILL.md`)
- Modify: `mazer/tests/test_explain_skills.py`, `mazer/tests/test_rules_language.py`
- Modify: `mazer/tests/test_plugin_layout.py`

**Interfaces:**
- Consumes: `model_facing_files()` e `PLUGIN_DIR` (Task 1).
- Produces: em `test_plugin_layout.py`, as constantes `USER_INVOKED: tuple[str, ...]` (os 7 nomes acima) e `MODEL_ONLY = ("git-discipline", "writing-php-comments")`, e `frontmatter_fields(skill: str) -> dict[str, str]` (pares chave/valor do frontmatter como texto cru). A Task 4 troca `mazer-po` por `mazer-product-owner` em `USER_INVOKED`.

- [ ] **Step 1: Escrever os testes que falham**

Em `TestPluginLayout`:
- `test_commands_dir_is_gone`: `not (PLUGIN_DIR / "commands").exists()`.
- `test_skill_name_matches_folder`: para toda pasta em `skills/`, `name` do frontmatter igual ao nome da pasta.
- `test_user_invoked_skills_carry_argument_hint`: todo nome de `USER_INVOKED` tem `argument-hint` não vazio.
- `test_only_explain_is_model_invocable_among_user_invoked`: `disable-model-invocation == "true"` em todos de `USER_INVOKED` menos `mazer-explain`; `mazer-explain` não tem a chave.
- `test_model_only_skills`: os de `MODEL_ONLY` não têm `disable-model-invocation` nem começam com `mazer-`.
- `test_skills_invoked_by_other_skills_stay_model_invocable`: para cada ocorrência de ``Invoke `/(mazer-[a-z-]+)` `` no corpo de qualquer skill, a skill alvo não tem `disable-model-invocation`.
- `test_allowed_tools_carried_over`: `mazer-language-review` tem `allowed-tools: ["Agent", "Read", "Edit", "Write", "AskUserQuestion"]`; `mazer-review-comments` tem `allowed-tools: ["Agent"]`.
- `test_frontmatter_field_order`: a ordem das chaves presentes segue a das Global Constraints.

- [ ] **Step 2: Rodar e ver falhar**

Run: `python3 -m unittest discover -s mazer/tests -p 'test_plugin_layout.py' -v`
Expected: FAIL nos testes novos.

- [ ] **Step 3: Mover o frontmatter e apagar `commands/`**

1. Para cada comando, copiar `argument-hint` e `allowed-tools` (quando houver) do frontmatter de `mazer/commands/<nome>.md` para o da skill, sem mudar o valor; acrescentar `disable-model-invocation: true` conforme as Global Constraints.
2. `git rm -r mazer/commands`.
3. No `sync-personas-conduct.sh`, apagar o bloco "Phase 1: Mirror commands to skills"; a fase 2 procura `.md` em `$PLUGIN_DIR/agents` e `$PLUGIN_DIR/skills`. Atualizar o comentário de cabeçalho.
4. Nos testes existentes, toda leitura de `COMMANDS_DIR / "<nome>.md"` passa a `SKILLS_DIR / "<nome>" / "SKILL.md"` com as mesmas asserções; `command_text` sai e quem o usa passa a `skill_text`; `test_skills_mirror_the_command_bodies` sai; `test_commands_and_mirrored_skills_exist` passa a verificar só a skill; em `TestAlreadyEnglishSurfaces.SURFACES`, `commands/<nome>.md` vira `skills/<nome>/SKILL.md`; checagens de comandos aposentados passam a olhar `SKILLS_DIR`.

- [ ] **Step 4: Sincronizar, testar e validar**

Run: `tools/sync-personas-conduct.sh | tail -1` duas vezes.
Expected: na segunda, `Updated: 0`.

Run: `python3 -m unittest discover -s mazer/tests -p 'test_*.py' 2>&1 | grep -E '^(Ran|OK|FAILED)'`
Expected: `OK`.

Run: `claude plugin validate mazer | grep -c '❯ skills:'; claude plugin validate mazer | grep -c '❯ commands:'`
Expected: `9` e `0`.

Run: `agy plugin validate mazer 2>&1 | grep -c 'commands: never loaded'`
Expected: `0`.

- [ ] **Step 5: Commit**

```bash
git add -A mazer tools/sync-personas-conduct.sh
git commit -m "refactor(mazer): remove commands/ e torna as skills a fonte única, com argument-hint e disable-model-invocation no frontmatter"
```

---

### Task 4: Renomear `mazer-po` para `mazer-product-owner`

**Files:**
- Move: `mazer/skills/mazer-po/` → `mazer/skills/mazer-product-owner/`
- Move: `mazer/personas/po-toolkit.md` → `mazer/personas/product-owner-toolkit.md`
- Modify: `mazer/skills/mazer-product-owner/SKILL.md` (`name`, fonte do marcador do toolkit), `README.md`, `mazer/README.md`, `mazer/tests/test_rules_language.py`, `mazer/tests/test_plugin_layout.py`, e qualquer outro arquivo com `mazer-po` ou `po-toolkit`

**Interfaces:**
- Consumes: `USER_INVOKED`, `model_facing_files()` (Tasks 1 e 3).

- [ ] **Step 1: Escrever o teste que falha**

Em `test_plugin_layout.py`: trocar `mazer-po` por `mazer-product-owner` em `USER_INVOKED`, e acrescentar a `test_no_legacy_names` a busca por `\bmazer-po\b` e por `po-toolkit` em `model_facing_files()`. Os READMEs ficam fora do teste: a seção de migração da Task 6 cita `/mazer-po`.

- [ ] **Step 2: Rodar e ver falhar**

Run: `python3 -m unittest discover -s mazer/tests -p 'test_plugin_layout.py' -v`
Expected: FAIL em `test_skill_name_matches_folder`/`test_user_invoked_skills_carry_argument_hint` (pasta inexistente) e em `test_no_legacy_names`.

- [ ] **Step 3: Renomear**

`git mv` das duas pastas/arquivos; `name: mazer-product-owner`; substituições `/mazer-po` → `/mazer-product-owner`, `\bmazer-po\b` → `mazer-product-owner`, `po-toolkit` → `product-owner-toolkit`. A sigla "PO" dentro do texto da persona (por exemplo "Senior PO / requirements engineer") fica como está.

- [ ] **Step 4: Sincronizar e testar**

Run: `tools/sync-personas-conduct.sh | tail -1` duas vezes; depois `python3 -m unittest discover -s mazer/tests -p 'test_*.py' 2>&1 | grep -E '^(Ran|OK|FAILED)'`
Expected: `Updated: 0` na segunda execução; `OK`.

- [ ] **Step 5: Commit**

```bash
tools/check-public-terms.sh
git add -A mazer README.md
git commit -m "feat(mazer): renomeia a skill mazer-po para mazer-product-owner"
```

---

### Task 5: Tirar a menção ao `/mazer-allow-git`

**Files:**
- Modify: `mazer/personas/_git-policy.md` (o parágrafo "History:" do comentário de cabeçalho)
- Modify: `mazer/tests/test_plugin_layout.py`

O parágrafo descreve um comando removido em 2026-09-19 e é inlinado no texto que o modelo lê. O histórico continua no git.

- [ ] **Step 1: Teste que falha** — `test_no_reference_to_removed_allow_git_command`: nenhum arquivo de `model_facing_files()` contém `mazer-allow-git`.
- [ ] **Step 2: Rodar e ver falhar** — `python3 -m unittest discover -s mazer/tests -p 'test_plugin_layout.py' -v`; Expected: FAIL nesse teste.
- [ ] **Step 3: Apagar o parágrafo "History:"** do comentário em `_git-policy.md` e rodar `tools/sync-personas-conduct.sh` duas vezes (segunda com `Updated: 0`).
- [ ] **Step 4: Rodar a suíte inteira** — Expected: `OK`.
- [ ] **Step 5: Commit**

```bash
git add -A mazer
git commit -m "fix(mazer): remove da política de git a menção ao comando mazer-allow-git, que não existe mais"
```

---

### Task 6: READMEs, CLAUDE.md e GEMINI.md

**Files:**
- Modify: `README.md`, `mazer/README.md`, `CLAUDE.md`, `GEMINI.md`

Conteúdo que cada arquivo passa a ter:
- **`README.md`**:
  - Plugin `mazer`.
  - Instalação no Claude Code em duas linhas (`claude plugin marketplace add nunomazer/mazer-ai-plugin`, `claude plugin install mazer@mazer-ai-plugin`) e a forma de um passo `/plugin install mazer --marketplace nunomazer/mazer-ai-plugin` (Claude Code 2.1.275 ou mais novo).
  - Antigravity com `--global` e `--workspace <dir>`.
  - Uma seção "Upgrading from mazer-core": no Claude Code, `claude plugin marketplace update mazer-ai-plugin` e depois `claude plugin install mazer@mazer-ai-plugin`; no Antigravity, `git pull` e `./tools/install-antigravity.sh --global`, que remove o link antigo. A seção avisa também que `/mazer-po` passou a `/mazer-product-owner`.
  - Uma linha dizendo que o menu do Claude Code mostra `mazer:mazer-engineer` e que basta digitar `/mazer-engineer`.
  - Árvore de layout nova, sem `commands/`.
- **`mazer/README.md`**: os mesmos nomes; a tabela de comandos passa a "skills you invoke"; os caminhos dos testes em `mazer/`; o teste novo do instalador na seção de testes.
- **`CLAUDE.md`**:
  - Um plugin, `mazer`, em `mazer/`.
  - Os "red flags" de caminho passam de `plugins/<name>/` para `mazer/`.
  - Convenção de nomes: "Skills the user invokes and agents carry the `mazer-` prefix: Antigravity calls a skill by its bare name, with no plugin namespace, so the prefix prevents collisions. Skills only the model triggers don't need it."
  - Sem a menção a `commands`.
  - Validação com `claude plugin validate mazer` e `agy plugin validate mazer`, além do `plugin-dev:plugin-validator`.
- **`GEMINI.md`**: a seção de suporte aos dois programas sem `commands/` e sem espelhamento; o sync passa a só sincronizar blocos entre marcadores; os caminhos passam a `mazer/`.

- [ ] **Step 1: Editar os quatro arquivos** conforme acima.
- [ ] **Step 2: Verificar**

Run: `claude plugin validate mazer 2>&1 | grep -c 'no line that installs'`
Expected: `0`.

Run: `git grep -n 'plugins/mazer-core\|mazer-core@\|commands/\|mazer-po\b\|po-toolkit' -- README.md mazer/README.md CLAUDE.md GEMINI.md`
Expected: só linhas da seção "Upgrading from mazer-core".

- [ ] **Step 3: Commit**

```bash
tools/check-public-terms.sh
git add README.md mazer/README.md CLAUDE.md GEMINI.md
git commit -m "docs: atualiza READMEs, CLAUDE.md e GEMINI.md para o plugin mazer e descreve a migração do mazer-core"
```

---

### Task 7: Verificação final e teste da migração

Sem arquivos novos. Cada passo registra a saída para o relatório final.

- [ ] **Step 1: Suítes**

```bash
python3 -m unittest discover -s mazer/tests -p 'test_*.py' 2>&1 | grep -E '^(Ran|OK|FAILED)'
bash mazer/hooks/tests/test-check-git-discipline.sh | tail -1
bash mazer/hooks/tests/test-git-discipline-antigravity.sh | tail -1
bash tools/tests/test-check-public-terms.sh | tail -1
bash tools/tests/test-install-antigravity.sh | tail -1
tools/sync-personas-conduct.sh | tail -1
tools/check-public-terms.sh
```
Expected: `OK`; `30 passed`, `24 passed`, `19 passed`, `8 passed`, todos com `0 failed`; `Updated: 0`; `No listed term and no credential pattern found.`

- [ ] **Step 2: Validadores**

Run: `claude plugin validate . && claude plugin validate mazer`
Expected: `✔ Validation passed` nos dois; 9 skills, 2 agentes, 1 hook, nenhum comando.

Run: `agy plugin validate mazer`
Expected: só os problemas que já existiam: os 2 agentes recusados (`tools` em texto e `model: sonnet`), os avisos de corpo acima de 24000 bytes em `mazer-code-reviewer`, `mazer-engineer`, `mazer-explain` e `mazer-product-owner`, o aviso sobre `hooks/hooks.json` e a nota do logo. Nenhum aviso sobre `commands`.

Se o agente `plugin-dev:plugin-validator` estiver disponível, rodá-lo sobre `mazer/`; se não estiver, registrar que o passo ficou de fora.

- [ ] **Step 3: Migração no Claude Code, em configuração descartável**

Com `SCRATCH` = pasta nova do scratchpad e `BASE=37c03e9` (último commit antes da Task 1):

```bash
git clone -q . "$SCRATCH/repo" && git -C "$SCRATCH/repo" checkout -q "$BASE"
export CLAUDE_CONFIG_DIR="$SCRATCH/cfg"
claude plugin marketplace add "$SCRATCH/repo"
claude plugin install mazer-core@mazer-ai-plugin
git -C "$SCRATCH/repo" checkout -q main
claude plugin marketplace update mazer-ai-plugin
jq .enabledPlugins "$SCRATCH/cfg/settings.json"
claude plugin install mazer@mazer-ai-plugin
claude plugin details mazer@mazer-ai-plugin
unset CLAUDE_CONFIG_DIR
```
Expected: depois do `update`, `enabledPlugins` tem `"mazer@mazer-ai-plugin"` e não tem `"mazer-core@mazer-ai-plugin"`; o `details` lista 9 skills, 2 agentes, 1 hook. Se a reescrita não acontecer, registrar a saída e levar ao usuário, sem contornar.

- [ ] **Step 4: Relatório ao usuário**

Resultado de cada passo acima e uma lista com:
- O link antigo do Antigravity na máquina do usuário. Ele resolve rodando `./tools/install-antigravity.sh --global`; o executor não roda o comando.
- O `enabledPlugins` do projeto, que o Claude Code reescreve na primeira atualização do marketplace.

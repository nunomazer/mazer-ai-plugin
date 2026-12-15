# Triagem em grupo no revisor de código — design

Data: 2026-12-14. Estado: aprovado.

## Intenção

Na triagem do `/mazer-code-reviewer`, o usuário muitas vezes quer descartar as sugestões e já leu o resumo inicial. Passar item por item até o fim só para pular custa tempo. A triagem ganha um modo em grupo, em que o usuário decide todos os itens numa resposta.

## Objetivos

- Depois do resumo, a primeira pergunta é se a triagem será item a item ou em grupo.
- Item a item mantém o fluxo atual, com a severidade no cabeçalho de cada item.
- Em grupo, uma lista agrupada por severidade, com número e título curto, e uma caixa no início de cada linha para a ação do item.

## Fora do escopo

- Mudar a análise, as severidades, o resumo além da numeração, ou o voto.
- Postar um comentário cujo texto o usuário não viu.

## Restrições

- A skill é lida pelo Claude Code e pelo Antigravity. A janela de seleção do Claude Code aceita no máximo 4 opções por pergunta e não existe no Antigravity, então a caixa é texto, preenchido na resposta.
- A lente de domínio exige mostrar o texto exato e esperar a confirmação de cada item antes de postar.

## Abordagens

- **Bloco de confirmação para os itens marcados para postar.** Escolhida pelo usuário: resolve a demora de pular e mantém a leitura do texto antes de postar, com um turno a mais só quando há algo para postar.
- **Postar direto com a marca.** Descartada: o comentário sairia com o nome do usuário sem o texto ter sido lido.
- **A lista apenas filtra.** Descartada: a marca de postar perde a função e cada comentário mantido custa um turno.

Onde fica: na fase 3 do `SKILL.md` do revisor e no README do plugin. Um bloco compartilhado em `personas/` não se paga, porque só o revisor tem triagem.

## Decisões

- **Numeração.** O resumo numera os achados de 1 a N, em ordem de severidade. O mesmo número aparece na lista em grupo, no cabeçalho do item individual e no bloco de confirmação.
- **Primeira pergunta.** Com dois achados ou mais, o revisor pergunta: item a item ou em grupo. Com um, vai direto ao item a item. (Decisão do construtor.)
- **Item a item.** O fluxo atual (`[p] Post`, `[e] Edit`, `[d] Discuss`, `[s] Skip`), com o cabeçalho `Item 3 de 7 · Importante · inline src/x.php:42`.
- **Em grupo.** Lista agrupada por severidade; cada linha com a caixa, o número e o título curto. A caixa vem marcada com a recomendação do revisor: `[p]` para Crítico e Importante, `[s]` para Sugestão. O usuário responde `ok`, uma forma curta (`2 s, 3 d`, com intervalos como `4-6 s`) ou a lista colada de volta com as caixas alteradas.

  ```text
  Crítico (bloqueante)
    [p] 1. Token gravado em log no retry
  Importante
    [p] 2. Falta teste do cancelamento
  Sugestão
    [s] 3. Renomear variável tmp
  Responda ok ou mude o que quiser: 2 s, 3 d
  ```

- **Depois da resposta.** Primeiro, um bloco com os itens marcados `p`, cada um com o local e o texto final do comentário. No bloco, `ok` posta todos, `e N` pede outro texto e posta, `s N` descarta. Nada é postado antes dessa resposta. Sem itens `p`, o bloco não aparece. Em seguida, os itens marcados `e` e `d` seguem o fluxo item a item. Por último, o voto.
- **Regra dura.** A aprovação de cada item passa a ser a marca na caixa somada ao texto visto no bloco; continua proibido postar em lote sem essa aprovação.
- **README.** O passo de triagem descreve os dois modos e o bloco de confirmação.
- **Teste.** Um teste fixa no `SKILL.md` a pergunta do modo, a caixa marcada pela recomendação, o bloco de confirmação e a regra dura.

## Para o construtor

- A redação exata dos textos da skill, seguindo o registro de linguagem e a regra de saída no idioma do usuário (os rótulos prescritos aparecem traduzidos).

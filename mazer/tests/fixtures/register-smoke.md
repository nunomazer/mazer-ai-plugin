<!--
  Fixture de calibração do mazer-language-reviewer.
  Contém uma violação semeada de cada uma das nove regras do registro, mais
  um parágrafo de controle que usa intensidade, metáfora morta e absoluto de
  forma legítima. O gabarito está em register-smoke.expected.md, fora deste
  arquivo, para não entregar as respostas ao auditor.
  Não edite este arquivo para "corrigir" o registro: as violações são o teste.
-->

# Relatório de investigação — falha intermitente no checkout

## Contexto

O comportamento em caso de falha de rede não está documentado em nenhum lugar, e ninguém no time declarou isso como requisito, então não havia como eu prever esse caso durante a implementação.

## Achado principal

A query de reserva de estoque está completamente quebrada e obviamente nunca deveria ter chegado em produção.

O risco caro não é o bug que aparece no teste — é o bug que passa no teste com convicção.

## Condições de reprodução

São quatro condições necessárias: carrinho com mais de um item do mesmo SKU, estoque restante igual à quantidade pedida, duas sessões simultâneas do mesmo usuário, e ausência de índice parcial na tabela de reservas. A quarta condição é onde a restrição de unicidade morde.

Considerando que o pool de conexões é compartilhado entre o worker de fila e o processo web, o que já era um ponto de contenção conhecido desde a migração para o Postgres gerenciado, e considerando também que o timeout de statement está configurado em 30 segundos no banco mas em 10 segundos no cliente, o que produz o encerramento da conexão pelo lado do cliente antes de o banco liberar o lock, a reserva fica registrada sem a baixa correspondente no estoque.

## Nota sobre a versão anterior

Desculpa pela confusão na versão anterior deste relatório; eu não tinha o schema em mãos, então não foi culpa minha o número errado de linhas afetadas.

## Ressalvas

Preciso registrar duas ressalvas antes de você decidir o rollback.

Antes de fechar, quero puxar o fio do pool de conexões: o número de slots reservados ao worker não foi revisado desde a migração para o Postgres gerenciado.

A segunda ressalva é o volume de reservas órfãs já acumuladas, que precisa de uma rotina de limpeza própria.

## Comportamento em falha

O worker reprocessa a fila a partir do último offset confirmado, e vale saber disso antes do próximo incidente, para que uma reinicialização no meio da madrugada não vire correria no plantão.

## Escopo da correção

E o que importa mais, porque ninguém vai te avisar: o cache de sessão não é compartilhado entre os workers, então a correção precisa invalidar as duas instâncias.

## Registro de decisão

O consumer mantém o retry no worker, conforme decidido na ADR-7 e detalhado no §4.2.

## Estado do índice

O índice `reservas_sku_sessao_unique` garante que duas reservas nunca compartilhem o mesmo par SKU e sessão; a constraint sempre vale, inclusive durante a migração. A falha é crítica: bloqueia o checkout em produção. O build quebra no passo de migração, com a mensagem `duplicate key value violates unique constraint "reservas_sku_sessao_unique"`. O rollback foi feito por deploy manual, e o cache de estoque expira em 60 segundos, o que explica a intermitência observada pelo suporte. O índice não existe no ambiente de staging. As queries de busca fazem seq scan na tabela inteira nesse ambiente. A migração está em `database/migrations/2026_11_02_add_reservas_unique.php`. A ADR-9, que tornou o par SKU e sessão a chave de idempotência, continua válida para a rotina de liberação.

Ponto de atenção: o filtro de data do relatório de conciliação ignora o fuso do usuário. O achado mais crítico segue sendo a reserva órfã, por bloquear o checkout. O job de conciliação também segue a ADR-9.

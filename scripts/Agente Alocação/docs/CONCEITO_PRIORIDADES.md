# Como a prioridade decide quem é alocado

Este documento explica, passo a passo, como o motor decide quem ocupa cada
vaga (slot) — ou seja, a ordem exata em que as regras são aplicadas. Serve de
referência rápida para não precisar reler `motor.py` toda vez.

**Duas etapas bem diferentes, nessa ordem:**

1. **Filtros obrigatórios (elegibilidade)** — decidem QUEM PODE concorrer.
   Quem não passa aqui é descartado por completo, não importa a prioridade
   cadastrada.
2. **Cascata de desempate (ordenação)** — só entra em jogo DEPOIS, para
   decidir, entre quem sobrou, quem vence.

Isso é a diferença central: prioridade (e semana preferencial, e semana
alternada) **não filtram elegibilidade** — elas só desempatam entre quem já
é elegível. Quem filtra elegibilidade são os filtros obrigatórios da etapa 1.

## Workflow completo (por slot)

```mermaid
flowchart TD
    A[Slot a preencher: DATA + DIA DA SEMANA] --> B{1o domingo do mes<br/>E dia = DOMINGO?}
    B -- sim --> B1[So concorre quem tem<br/>CEIA ALTERNADA = true<br/>e ainda nao participou<br/>no ciclo atual da CEIA]
    B -- nao --> C
    B1 --> C

    C[Passada NORMAL: aplica cascata<br/>de filtros obrigatorios, na ordem] --> C1
    C1[1. Cota mensal/local ja atingida?] -->|estourou| X1[fora]
    C1 -->|ok| C2
    C2[2. Bloqueado por Excluse?] -->|sim| X1
    C2 -->|nao| C3
    C3[3. Aniversario nessa data?] -->|sim| X1
    C3 -->|nao| C4
    C4["4. Descanso cruzado<br/>(domingo <-> quarta, 7 dias)?"] -->|bloqueado| X1
    C4 -->|ok| C5
    C5["5. Tema/nivel compativel?<br/>(so QUARTA-FEIRA)"] -->|incompativel| X1
    C5 -->|ok| C6
    C6[6. Bloqueado por rodizio<br/>de NIVEL - SENIOR/PLENO/JUNIOR?] -->|sim, ja venceu recente| X1
    C6 -->|nao| C7
    C7["7. SEMANA PREFERENCIAL != 0<br/>E nao bate com a semana do slot?<br/>(ignorado no 1o dom. c/ CEIA)"] -->|nao bate| X1
    C7 -->|bate ou nao tem pref| C8
    C8[8. Vizinhanca de datas /<br/>colisao com linha vizinha?] -->|colide, sem sinc| X1
    C8 -->|ok| C9
    C9[9. Descanso minimo de 7 dias<br/>desde a ultima vez?] -->|violou, sem sinc| X1
    C9 -->|ok| D[ELEGIVEL na passada normal]

    D --> E{Sobrou alguem elegivel?}
    X1 --> E
    E -- sim --> G[Cascata de DESEMPATE<br/>ver secao abaixo]
    E -- nao, pool vazio --> F["RESGATE (ultimo recurso)<br/>so ALOCAR TODOS OS MESES=false<br/>E ALOCACAO EXTRA=true<br/>ignora cota, descanso, tema,<br/>semana preferencial -- so respeita<br/>Excluse + aniversario + vizinhanca"]
    F --> F1{Sobrou alguem no resgate?}
    F1 -- sim --> G
    F1 -- nao --> H[SEM ALOCACAO]

    G --> Z[Vencedor = primeiro da lista ordenada]
```

## Etapa 1 — Filtros obrigatórios (na ordem em que o código aplica)

Aplicados dentro de `avaliar_candidatos_para_slot`, passada normal (função
`_avaliar_e_escolher` em `motor.py`). Qualquer um destes elimina o candidato
por completo — ele nem chega na cascata de desempate:

1. **CEIA ALTERNADA** (só no 1º domingo do mês em DOMINGO): quem tem
   `ceia_alternada=False`, ou já participou no ciclo atual da CEIA, é excluído.
   Ver [[CONCEITO_CEIA_ALTERNADA]].
2. **Cota mensal / REPETIÇÃO MENSAL e ALOCAR TODOS OS MESES**:
   - `REPETIÇÃO MENSAL` ($R$): total de vezes que o colaborador deve aparecer no
     mês aplicável (`cota_base = max(1, repeticao_mensal)`). Se já atingiu a cota do
     mês, fica fora.
   - Em **DOMINGO**, a contagem mensal cruza as participações reais de CEIA e
     MINISTRO. A CEIA não move a hierarquia normal, mas conta como uma ocorrência
     do mês para `REPETIÇÃO MENSAL`. Assim, `REPETIÇÃO MENSAL = 1` + CEIA no mês
     deixa a quota mensal satisfeita; `REPETIÇÃO MENSAL = 2` + CEIA deixa faltar
     uma ocorrência.
   - Em **DOMINGO**, se `ALOCAR TODOS OS MESES = False`: o colaborador só pode
     participar do seu mês natural dentro da Ronda. Se já foi alocado em outro mês
     desta mesma Ronda, fica inelegível neste mês (não afeta slots de CEIA, que
     possuem ciclo próprio de rotação).
   - Se `ALOCAR TODOS OS MESES = True`: participa em todos os meses da Ronda,
     com a cota de $R$ vezes em cada mês.
3. **Excluse**: bloqueio explícito cadastrado na aba `Excluse` para
   aquele NOME + DEPARTAMENTO + FUNÇÃO + data. Fora.
4. **Aniversário**: dia/mês da data bate com a data de nascimento? Fora.
5. **Descanso cruzado** (domingo↔quarta, 7 dias): serviu como MINISTRO no
   outro dia da semana há menos de 7 dias? Fora.
6. **Compatibilidade de tema/nível** (só QUARTA-FEIRA): o `TEMA` cadastrado
   do colaborador precisa bater exatamente com o nível exigido pelo slot
   (SENIOR/PLENO/JUNIOR, calculado a partir da lição da semana). Não bate?
   Fora.
7. **Rodízio por nível**: mesmo dentro do nível certo, quem venceu
   recentemente nesse nível (dentro da janela = tamanho do nível − 1) fica
   bloqueado até todos os outros do mesmo nível já terem sido escalados.
8. **SEMANA PREFERENCIAL**: fora do 1º domingo sujeito a CEIA ALTERNADA, se o
   colaborador tem `semana_preferencial != 0` e a semana do slot **não**
   bate com essa preferência, ele é excluído — não concorre àquela vaga de
   jeito nenhum. Só concorre nas semanas que batem com a preferência dele (ou em
   qualquer semana, se `semana_preferencial == 0`). No 1º domingo com CEIA ALTERNADA,
   a CEIA sobrepõe a semana preferencial (candidatos da CEIA com semana != 1 não
   são excluídos, pois o ciclo da CEIA tem precedência).
9. **Vizinhança de datas / colisão de linha vizinha**: mesma pessoa em
   linhas adjacentes da agenda (a menos que tenha `sinc_colaborador`
   natural apontando pra lá).
10. **Descanso mínimo de 7 dias** desde a última vez que serviu (a menos que
    tenha `sinc_colaborador` forçando a sincronia).

Antes destes filtros normais, em `D. MINISTROS / MINISTRO / QUARTA-FEIRA`,
o processo avalia reservas `FIXO_RECORRENTE`. Esse tipo de alocação não é
um candidato com prioridade alta: é uma reserva de data. Se a recorrência
aplica, a vaga é preenchida pela reserva e o rodízio normal não executa para
aquele slot. Se não aplica, a regra fixa fica fora do pool normal. Ver
`CONCEITO_QUARTA_FEIRA.md`.

Se **ninguém** sobreviver a essa cascata, o motor tenta o **RESGATE**
(`ignorar_vizinhanca_e_descanso=True`): pool restrito a quem tem
`ALOCAR TODOS OS MESES=false` **e** `ALOCAÇÃO EXTRA=true`, e dentro desse
pool só valem Excluse + aniversário + vizinhança — cota mensal, descanso
mínimo, tema/nível **e semana preferencial não bloqueiam no resgate**. É a
única situação em que alguém pode ser alocado fora da semana que pediu — e
só como último recurso, quando não sobra mais ninguém elegível na passada
normal.

## Etapa 2 — Cascata de desempate (`chave_ordenacao_candidato`)

Só entre quem sobreviveu à etapa 1 (normal ou resgate). Ordena do "melhor"
pro "pior" nesta ordem exata — cada critério só desempata quando o(s)
anterior(es) empataram:

| # | Critério | Como funciona |
|---|---|---|
| 1 | **Reserva de CEIA** | Se a função tem restrição de CEIA e o slot NÃO é a CEIA, quem tem `ceia_alternada=True` é empurrado pra trás — reservado pra vaga de CEIA em vez de "gasto" num domingo comum. |
| 2 | **SEMANA PREFERENCIAL (rank)** | No 1º domingo com CEIA ALTERNADA, este critério é neutralizado (rank 0 para todos os candidatos da CEIA, permitindo que a PRIORIDADE ordene o ciclo). Nos demais casos: 3 níveis: **0** = pediu exatamente esta semana (vence sempre); **1** = não tem preferência cadastrada (neutro); **2** = pediu outra semana, só chega aqui via resgate. Rank 0 sempre vence rank 1, mesmo que a prioridade cadastrada dele seja pior. |
| 3 | **SEMANA ALTERNADA** | Quem tem `semana_alternada=True` e não respeitou o descanso mínimo desde a última vez é penalizado (empurrado pro fim). |
| 4 | **PRIORIDADE** | Número cadastrado (`PRIORIDADE`, menor = melhor). **Só decide quando os 3 critérios acima empataram** (ou no 1º domingo de CEIA, onde rank de preferência é neutro). |

Ou seja: **PRIORIDADE é o critério de desempate de MENOR peso** dos quatro
ativos hoje — só é consultado quando ninguém se destacou por CEIA, SEMANA
PREFERENCIAL ou SEMANA ALTERNADA. Isso é intencional (pedido do Clayton em
2026-09-08): antes, SEMANA PREFERENCIAL era só um booleano de
"violou/não violou", e dois candidatos empatados nesse booleano (um que
pediu a semana e bateu, outro que não tem preferência nenhuma) caíam direto
pra PRIORIDADE — ignorando que um deles pediu aquela semana especificamente.
Agora quem bate a preferência vence sempre, independente da prioridade.

## Continuidade da hierarquia entre Rondas/execuções

DOMINGO tem continuidade de hierarquia entre execuções mensais. Uma nova
execução não começa sempre na prioridade 1: ela reconstrói a última âncora
lendo o histórico persistido.

A fonte de verdade é a combinação:

1. `AppAnualGlobal` / `CLAUDE_AppAnualGlobal`: confirma quem ficou realmente
   escalado em cada data.
2. `LOG_AUDITORIA` / `CLAUDE_LOG_AUDITORIA`: explica o motivo da decisão e
   informa `CONSOME_HIERARQUIA`.

Somente decisões com `CONSOME_HIERARQUIA=TRUE`, confirmadas pela agenda,
movem a âncora da hierarquia normal. A auditoria nunca pode mover o cursor
sozinha: se o log disser que alguém consumiu a hierarquia mas a agenda não
tiver essa alocação na mesma data/grupo/função, a execução deve gerar
diagnóstico explícito.

Para `D. MINISTROS / MINISTRO / DOMINGO`, essa reconstrução tem uma data de
corte histórica configurada por `PASTOREIO_DATA_CORTE_HISTORICO`. O marco
oficial atual é `2026-10-01`: decisões anteriores são legado do algoritmo
antigo e não reconstruem cursor, ciclo de CEIA, replay de Rondas, lacunas,
GAP_FILL/RESGATE ou cotas do novo motor. A agenda antiga continua sendo fato
real para filtros temporais quando necessário (por exemplo, descanso cruzado
com uma quarta-feira imediatamente antes do corte).

### O que consome a hierarquia normal

Consome (`CONSOME_HIERARQUIA=TRUE`):

- alocação normal de DOMINGO pela hierarquia;
- alocação normal usada para completar a Ronda, desde que seja uma vitória
  normal e não uma cota adicional.

Não consome (`CONSOME_HIERARQUIA=FALSE`):

- CEIA ALTERNADA, que tem ciclo próprio, embora conte para a quota mensal de
  `REPETIÇÃO MENSAL`;
- repetição mensal adicional;
- alocação adicional causada por `ALOCAR TODOS OS MESES`;
- resgate;
- preenchimento/reorganização de lacuna;
- `SEM ALOCAÇÃO`.

A fila normal usa sempre o cursor normal atual. Quando uma pessoa entra apenas
para cumprir `REPETIÇÃO MENSAL` ou `ALOCAR TODOS OS MESES`, essa decisão é
uma obrigação mensal: ela pode aparecer na escala e contar para a quota do mês,
mas não altera o cursor. Um candidato analisado e rejeitado por quota, CEIA,
Excluse, aniversário, descanso, vizinhança ou qualquer outro filtro também não
é consumido.

### Como a próxima execução começa

Ao iniciar uma execução mensal, o sistema:

1. lê a agenda persistida;
2. lê a auditoria;
3. filtra as decisões com `CONSOME_HIERARQUIA=TRUE`;
4. confirma que cada decisão existe na agenda real;
5. escolhe a última decisão válida em ordem cronológica;
6. localiza o colaborador na hierarquia atual de `BP ALGORITIMO`;
7. começa pelo próximo elemento da lista atual, com wraparound.

O cursor persiste identidade de colaborador, não apenas número histórico de
prioridade. Se a prioridade mudou entre meses, a posição é resolvida contra
a hierarquia atual. Se a última âncora deixou de existir ou foi desativada,
o sistema procura a âncora válida anterior; se não houver nenhuma, começa do
início da hierarquia atual.

Prioridades não precisam ser sequenciais. Para `1, 3, 7, 10`, se a última
âncora atual é prioridade `3`, a próxima tentativa é prioridade `7`, não
`4`. Se a última âncora for o último elemento, a próxima tentativa volta ao
primeiro.

## Intenção da vaga e transição de estado

O motor deve saber **por que a vaga existe** antes de tratar essa decisão
como avanço da hierarquia. Para DOMINGO, a arquitetura usa uma intenção
equivalente a:

- `NORMAL_ROTATION`: vaga da fila normal; pode mover o cursor.
- `MONTHLY_REPEAT`: vaga para completar `REPETIÇÃO MENSAL`; não move cursor.
- `EVERY_MONTH_OBLIGATION`: vaga para cumprir `ALOCAR TODOS OS MESES`; não
  move cursor.
- `CEIA`: primeiro domingo pelo ciclo próprio da CEIA; não move cursor, mas
  conta para a quota mensal.
- `RESCUE`, `GAP_FILL`, `REORGANIZATION`, `SYNCHRONIZATION`: decisões de
  exceção/infraestrutura; não devem ser confundidas com avanço normal da
  hierarquia.

A transição de cursor é centralizada pelo resultado da decisão: somente
`consome_hierarquia=true` troca a âncora para o vencedor. O último vencedor
cronológico e a última âncora da hierarquia não são sinónimos.

### Tipo do dia, intenção e política de seleção

Em DOMINGO, `TIPO_DIA` não é sinónimo de motivo da alocação. Um dia pode ser:

- `CEIA`: primeiro domingo do mês tratado pelo ciclo próprio da CEIA.
- `DOMINGO_NORMAL`: qualquer outro domingo.

Um `DOMINGO_NORMAL` pode existir por intenções diferentes:

- `NORMAL_ROTATION`: escolhe pela política `SUNDAY_HIERARCHY` e consome cursor.
- `MONTHLY_REPEAT` ou `EVERY_MONTH_OBLIGATION`: escolhe pela política
  `MONTHLY_OBLIGATION` e não consome cursor.
- `GAP_FILL`: explica que há uma lacuna a preencher, mas usa uma política
  explícita (`GAP_FILL_EXTRA_HIERARCHY`). Lacuna não deve criar uma hierarquia
  paralela implícita nem mover o cursor normal.

Assim, uma lacuna responde "por que esta data precisa ser preenchida"; a
política de seleção responde "como escolhemos a pessoa". Auditoria e
diagnósticos devem registrar os dois campos separadamente.

## Diagnóstico estruturado de uma alocação de DOMINGO

Para investigar uma data específica de DOMINGO sem alterar estado, use:

```
uv run python "scripts/Agente Alocação/diagnosticar_alocacao_domingo.py" --data AAAA-MM-DD
```

O diagnóstico é read-only e reutiliza a política do motor
(`diagnosticar_escolha_slot`). Ele mostra `TIPO_DIA`, intenção da vaga,
política de seleção, cursor antes/depois, hierarquia carregada do
BP ALGORITIMO, candidatos avaliados por passada (`NORMAL`, eventual quebra de
rodízio de nível, `RESGATE`), motivos de rejeição, quota mensal, CEIA no mês
e vencedor.

Use este trace antes de alterar regra: se a passada normal falhou por filtros
reais e o RESGATE escolheu o primeiro elegível do pool permitido, não há
correção de política a fazer apenas porque o resultado parece inesperado.

### Por que isso garante o comportamento de "ALOCAR TODOS OS MESES + preferência = sempre o primeiro escolhido"

Combinando a etapa 1.8 (filtro obrigatório) com a etapa 2.2 (rank 0 sempre
vence): quem tem `ALOCAR TODOS OS MESES=true` e uma `SEMANA PREFERENCIAL`
cadastrada:

- **Nunca** é considerado fora da semana que pediu (etapa 1.8 o exclui).
- **Sempre** vence dentro da semana que pediu, contra qualquer outro
  candidato sem essa preferência específica (etapa 2.2, rank 0 > rank 1) —
  a menos que outro filtro obrigatório da etapa 1 (Excluse, aniversário,
  tema/nível, descanso, rodízio de nível, vizinhança) o bloqueie primeiro,
  caso em que ele nem chega na etapa 2 e outra pessoa é alocada.

Não precisou de código específico pra "ATM = garantido" — é consequência
direta de combinar o filtro obrigatório com o rank de desempate.

## Critérios desativados (comentados no código, não apagados)

Existiam mais critérios na cascata de desempate antes da revisão pedida
pelo Clayton em 2026-09-06 (sincronismo, crédito do mês anterior, "ainda não
usou ALOCAR TODOS OS MESES este mês", zumbi prioritário em QUARTA, histórico
total de alocações, sorteio aleatório de empate final). Ficam comentados em
`chave_ordenacao_candidato`, prontos para reativar quando a revisão dos 4
critérios principais (CEIA / SEMANA PREFERENCIAL / SEMANA ALTERNADA /
PRIORIDADE) estiver validada em produção.

## Referências

- [[CONCEITO_CEIA_ALTERNADA]] — detalha o filtro/fase de CEIA e as 4 fases
  de `alocar_grupo` para grupos DOMINGO.
- [[CONCEITO_CICLO]] — conceito de rotação/ciclo em que as Rondas se
  encaixam.
- [[CONCEITO_QUARTA_FEIRA]] — regras próprias da quarta-feira, incluindo
  `FIXO_RECORRENTE`.
- `src/pastoreio_orquestrador/motor.py`: `avaliar_candidatos_para_slot`
  (etapa 1), `chave_ordenacao_candidato` (etapa 2), `_avaliar_e_escolher`
  (junta as duas + resgate).

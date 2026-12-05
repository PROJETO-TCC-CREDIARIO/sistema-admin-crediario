# Regras de negócio e proposta de modelagem

Este documento consolida as regras da primeira versão do sistema de crediário e
define uma proposta de estrutura para os models Django. A implementação dos
models e das migrações deve seguir estas decisões; qualquer mudança deve ser
documentada antes de alterar dados financeiros.

## 1. Decisões da primeira versão

- Os nomes dos models e campos serão em português, no singular e em `snake_case`.
- Valores monetários serão `DecimalField(max_digits=12, decimal_places=2)`,
  correspondendo a valores em reais com duas casas decimais e limite de
  R$ 9.999.999.999,99 por campo. Os cálculos usarão `Decimal`, nunca `float`.
- Telefone e endereço do cliente serão opcionais; nome será obrigatório. Não
  será exigido CPF ou outro documento pessoal nesta versão.
- O parcelamento será mensal. O administrador informa a quantidade e o
  vencimento da primeira parcela.
- Os vencimentos seguintes manterão o dia do vencimento inicial. Quando o mês
  não tiver esse dia, será usado o último dia do mês. O cálculo sempre será
  ancorado no vencimento inicial: por exemplo, dia 31 resulta em 28 ou 29 de
  fevereiro e volta ao dia 31 no mês seguinte que o possuir.
- A data da primeira parcela não poderá anteceder a data da venda. Se a venda
  for registrada com datas passadas, parcelas já vencidas serão consideradas
  vencidas imediatamente.
- Clientes poderão ser excluídos fisicamente somente se não tiverem vendas. Se
  houver qualquer venda, a exclusão será substituída pela desativação.
- Vendas nunca serão excluídas fisicamente. Enquanto ainda não existir nenhum
  registro de pagamento para suas parcelas, data, valor total e plano de
  parcelas poderão ser corrigidos em uma operação atômica. O cliente associado
  não poderá ser trocado depois da criação. Depois de existir qualquer
  pagamento, mesmo cancelado, os dados financeiros da venda serão imutáveis.
  A primeira versão não terá cancelamento de venda.
- Pagamentos válidos não poderão ser editados nem excluídos. Um erro será
  corrigido cancelando o pagamento com motivo e registrando outro pagamento
  correto.
- A data do pagamento será preenchida inicialmente com a data local atual.
  Datas anteriores poderão ser informadas para registrar recebimentos
  ocorridos; datas futuras não serão aceitas.
- O cancelamento de pagamento registrará data e hora, motivo e usuário
  responsável. O usuário responsável será opcional apenas para operações
  importadas ou de sistema sem usuário autenticado.
- Juros, multas, pagamentos por cartão, integrações bancárias e distribuição de
  um pagamento entre várias parcelas não fazem parte desta versão.

## 2. Models e campos

Os campos abaixo são a proposta para a primeira implementação. O Django cria a
chave primária automaticamente; os campos `criado_em` e `atualizado_em` são
datas e horas com fuso horário.

### Cliente

| Campo | Tipo proposto | Regra |
|---|---|---|
| `nome` | `CharField(max_length=150)` | Obrigatório. |
| `telefone` | `CharField(max_length=20, blank=True)` | Opcional; texto para preservar formatação e prefixos. |
| `endereco` | `TextField(blank=True)` | Opcional; endereço em um único campo nesta versão. |
| `ativo` | `BooleanField(default=True)` | Inativos não podem receber novas vendas. |
| `criado_em` | `DateTimeField(auto_now_add=True)` | Registro da criação. |
| `atualizado_em` | `DateTimeField(auto_now=True)` | Registro da última atualização cadastral. |

Um cliente pode ter nenhuma ou várias vendas. Uma venda referencia exatamente
um cliente. O relacionamento da venda com o cliente deve proteger o histórico
(`on_delete=PROTECT`).

### Venda

| Campo | Tipo proposto | Regra |
|---|---|---|
| `cliente` | `ForeignKey(Cliente, on_delete=PROTECT)` | Obrigatório; o cliente deve estar ativo no momento da criação. |
| `data_venda` | `DateField(default=timezone.localdate)` | Data comercial da venda. |
| `valor_total` | `DecimalField(max_digits=12, decimal_places=2)` | Maior que zero. |
| `quantidade_parcelas` | `PositiveIntegerField` | Pelo menos 1; não pode gerar parcelas de valor zero. |
| `primeiro_vencimento` | `DateField` | Obrigatório e igual ou posterior à data da venda. |
| `criado_em` | `DateTimeField(auto_now_add=True)` | Registro de criação. |
| `atualizado_em` | `DateTimeField(auto_now=True)` | Registro de atualização permitido antes de qualquer pagamento. |

Uma venda pertence a um cliente e possui uma ou mais parcelas. A quantidade e
o vencimento inicial são armazenados para preservar os termos registrados.
A situação da venda será calculada a partir das parcelas e não será uma fonte
independente de saldo.

### Parcela

| Campo | Tipo proposto | Regra |
|---|---|---|
| `venda` | `ForeignKey(Venda, on_delete=PROTECT)` | Obrigatório. |
| `numero` | `PositiveIntegerField` | Começa em 1; único dentro da venda. |
| `valor_original` | `DecimalField(max_digits=12, decimal_places=2)` | Maior que zero; não muda por atraso ou pagamento. |
| `vencimento` | `DateField` | Vencimento individual calculado a partir da primeira data. |
| `criado_em` | `DateTimeField(auto_now_add=True)` | Registro de criação. |

Deve existir uma restrição de unicidade para `(venda, numero)`. A parcela não
armazenará saldo nem situação como valores editáveis; esses dados serão
calculados a partir dos pagamentos válidos e da data atual.

### Pagamento

| Campo | Tipo proposto | Regra |
|---|---|---|
| `parcela` | `ForeignKey(Parcela, on_delete=PROTECT)` | Cada pagamento pertence a exatamente uma parcela. |
| `valor` | `DecimalField(max_digits=12, decimal_places=2)` | Maior que zero e não superior ao saldo no momento do registro. |
| `data_pagamento` | `DateField(default=timezone.localdate)` | Data do recebimento; não pode estar no futuro. |
| `status` | `CharField` com opções `valido` e `cancelado` | Apenas pagamentos válidos entram nos cálculos. |
| `criado_em` | `DateTimeField(auto_now_add=True)` | Registro da criação do lançamento. |
| `cancelado_em` | `DateTimeField(null=True, blank=True)` | Data e hora do cancelamento; preenchida apenas ao cancelar. |
| `motivo_cancelamento` | `TextField(blank=True)` | Obrigatório quando o pagamento é cancelado. |
| `cancelado_por` | `ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=PROTECT)` | Usuário que realizou o cancelamento, quando autenticado. |

Uma parcela pode ter vários pagamentos. Pagamentos cancelados permanecem no
banco para auditoria e nunca são apagados fisicamente. O estado, a data, o
motivo e o responsável pelo cancelamento devem ser coerentes: um pagamento
válido não tem dados de cancelamento; um pagamento cancelado tem data e motivo.

## 3. Relacionamentos

```text
Cliente 1 ─── N Venda 1 ─── N Parcela 1 ─── N Pagamento
```

- `Cliente → Venda`: um cliente pode ter várias vendas; cada venda tem um
  cliente.
- `Venda → Parcela`: uma venda gera a quantidade de parcelas informada; cada
  parcela pertence a uma venda.
- `Parcela → Pagamento`: uma parcela pode receber nenhum ou vários pagamentos;
  cada pagamento liquida somente uma parcela.
- Os vínculos financeiros usam proteção contra exclusão (`PROTECT`) para que
  um registro não possa apagar em cascata seu histórico.
- Um cliente inativo continua relacionado às vendas e aos pagamentos antigos,
  mas não pode ser selecionado para uma venda nova.

## 4. Geração e arredondamento das parcelas

1. Validar que o valor total é positivo, a quantidade é pelo menos 1 e todas as
   parcelas podem ter pelo menos R$ 0,01. Portanto, a quantidade de parcelas
   não pode exceder o valor total convertido em centavos.
2. Converter o valor para centavos com `Decimal`; não converter para `float`.
3. Dividir os centavos inteiros pela quantidade. As primeiras `N - 1`
   parcelas recebem o quociente; a última recebe o saldo restante.
4. Criar a venda e todas as parcelas dentro da mesma transação atômica.

Exemplo: R$ 100,00 = 10.000 centavos; `10.000 // 3 = 3.333`. As parcelas
resultam em R$ 33,33, R$ 33,33 e R$ 33,34. A soma é exatamente R$ 100,00.

## 5. Pagamentos, saldo e situação

Para cada parcela:

```text
total_pago = soma dos valores dos pagamentos com status "valido"
saldo = valor_original - total_pago
```

O saldo não pode ficar negativo. O servidor deve recalculá-lo no banco ao
registrar ou cancelar um pagamento; não deve confiar em saldo enviado pelo
navegador. O registro e o cancelamento de pagamentos devem usar transação
atômica e validar novamente o saldo dentro da operação.

A situação da parcela é derivada nesta ordem:

1. `Paga`: saldo igual a zero.
2. `Vencida`: saldo maior que zero e vencimento anterior à data local atual.
   Essa regra também se aplica à parcela parcialmente paga.
3. `Parcial`: saldo maior que zero, existe pagamento válido e ainda não venceu.
4. `Pendente`: nenhum pagamento válido, saldo positivo e ainda não venceu.

O vencimento é atraso somente quando `vencimento < timezone.localdate()`.
Vencimento na data de hoje não está atrasado. Ao cancelar um pagamento, seu
valor deixa de compor `total_pago`; o saldo reabre e a parcela pode voltar a ser
vencida.

A situação da venda será calculada pelas parcelas:

- `Quitada`: todas as parcelas têm saldo zero.
- `Vencida`: existe pelo menos uma parcela vencida com saldo positivo.
- `Parcial`: há pagamento válido, saldo aberto e nenhuma parcela vencida.
- `Em aberto`: não há pagamentos válidos nem parcelas vencidas.

## 6. Inadimplência e dashboard

- Um cliente é inadimplente se tiver ao menos uma parcela vencida com saldo
  positivo. A contagem considera clientes distintos e inclui clientes inativos,
  pois desativar um cadastro não elimina sua dívida.
- O valor em atraso do cliente é a soma dos saldos de todas as suas parcelas
  vencidas.
- O total a receber é a soma dos saldos positivos de todas as parcelas ainda
  não quitadas, incluindo as que ainda não venceram.
- O total recebido é a soma histórica dos pagamentos válidos; pagamentos
  cancelados não entram no total.
- A quantidade de clientes é apresentada no total e pode ser discriminada
  entre ativos e inativos.
- Os indicadores devem ser agregados a partir dos registros persistidos, sem
  dados de demonstração.
- Datas de negócio usam `timezone.localdate()` e a zona horária configurada no
  projeto.

## 7. Integridade e operações atômicas

- Aplicar validações nos formulários e também no servidor/modelo; quando
  possível, reforçar valores positivos e unicidade com restrições do banco.
- Criar venda e parcelas na mesma transação; falha na criação de qualquer
  parcela deve reverter a operação inteira.
- Registrar e cancelar pagamentos em transação; validar o saldo novamente
  durante a operação para evitar pagamentos acima do saldo restante.
- Não alterar o valor original da parcela por atraso, juros ou multa.
- Não excluir fisicamente parcelas ou pagamentos vinculados ao histórico.
- Uma correção de pagamento é registrada pelo cancelamento motivado do
  lançamento original e pela criação de um novo lançamento correto.

## 8. Autenticação e permissões

- As páginas de clientes, vendas, pagamentos, inadimplência e dashboard exigem
  autenticação. Usuários autenticados podem consultar os dados.
- Operações de escrita exigem as permissões nativas do Django:
  `add_cliente`, `change_cliente`, `delete_cliente`, `add_venda` e
  `add_pagamento`, no aplicativo `core`.
- Usuários e grupos são administrados pelo Django Admin. Conceda somente as
  permissões necessárias a cada perfil; novos usuários não recebem permissões
  de escrita automaticamente.
- O login da aplicação fica em `/login/`; a saída é feita por formulário POST
  protegido por CSRF. As operações POST também exigem token CSRF.

import calendar
from datetime import date
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models, transaction
from django.db.models import Q, Sum
from django.db.models.deletion import ProtectedError
from django.utils import timezone


CENTAVO = Decimal("0.01")
ZERO = Decimal("0.00")


def _centavos(valor):
    return int(valor * 100)


def _valor_de_centavos(valor):
    return (Decimal(valor) / Decimal(100)).quantize(CENTAVO)


def _vencimento_mensal(data_inicial, meses):
    indice_mes = data_inicial.year * 12 + data_inicial.month - 1 + meses
    ano, indice_mes = divmod(indice_mes, 12)
    mes = indice_mes + 1
    if ano > date.max.year:
        raise ValidationError(
            {"primeiro_vencimento": "A data das parcelas excede o limite suportado."}
        )
    dia = min(data_inicial.day, calendar.monthrange(ano, mes)[1])
    return date(ano, mes, dia)


class HistoricoFinanceiroQuerySet(models.QuerySet):
    def delete(self):
        registros = list(self)
        if not registros:
            return 0, {}
        raise ProtectedError(
            "Registros financeiros não podem ser excluídos fisicamente.",
            registros,
        )

    def update(self, **kwargs):
        raise ValidationError(
            "Registros financeiros devem ser alterados por operações validadas."
        )

    def bulk_create(self, objs, **kwargs):
        raise ValidationError(
            "Registros financeiros devem ser criados por operações validadas."
        )


class HistoricoFinanceiroManager(
    models.Manager.from_queryset(HistoricoFinanceiroQuerySet)
):
    pass


class Cliente(models.Model):
    nome = models.CharField(max_length=150)
    telefone = models.CharField(max_length=20, blank=True)
    endereco = models.TextField(blank=True)
    ativo = models.BooleanField(default=True)
    criado_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.nome

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.pk and self.vendas.exists():
            if self.ativo:
                self.ativo = False
                self.save(update_fields={"ativo", "atualizado_em"})
            return 0, {}
        return super().delete(*args, **kwargs)


class Venda(models.Model):
    cliente = models.ForeignKey(
        Cliente,
        on_delete=models.PROTECT,
        related_name="vendas",
    )
    data_venda = models.DateField(default=timezone.localdate)
    valor_total = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(CENTAVO)],
    )
    quantidade_parcelas = models.PositiveIntegerField(
        validators=[MinValueValidator(1)]
    )
    primeiro_vencimento = models.DateField()
    criado_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    objects = HistoricoFinanceiroManager()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(valor_total__gt=0),
                name="venda_valor_total_positivo",
            ),
            models.CheckConstraint(
                condition=Q(quantidade_parcelas__gt=0),
                name="venda_quantidade_parcelas_positiva",
            ),
        ]

    def __str__(self):
        return f"Venda {self.pk} - {self.cliente}"

    def clean(self):
        errors = {}
        if self.valor_total is not None and self.quantidade_parcelas:
            total_centavos = _centavos(self.valor_total)
            if self.quantidade_parcelas > total_centavos:
                errors["quantidade_parcelas"] = (
                    "A quantidade de parcelas não pode gerar parcelas sem valor."
                )

        if (
            self.data_venda
            and self.primeiro_vencimento
            and self.primeiro_vencimento < self.data_venda
        ):
            errors["primeiro_vencimento"] = (
                "O primeiro vencimento não pode anteceder a data da venda."
            )

        if self.cliente_id:
            if not self.pk and not Cliente.objects.filter(
                pk=self.cliente_id,
                ativo=True,
            ).exists():
                errors["cliente"] = "A venda exige um cliente ativo."

        if self.pk:
            anterior = type(self)._base_manager.filter(pk=self.pk).first()
            if anterior:
                if anterior.cliente_id != self.cliente_id:
                    errors["cliente"] = (
                        "O cliente associado à venda não pode ser alterado."
                    )

                plano_alterado = any(
                    getattr(anterior, campo) != getattr(self, campo)
                    for campo in (
                        "data_venda",
                        "valor_total",
                        "quantidade_parcelas",
                        "primeiro_vencimento",
                    )
                )
                if plano_alterado and Pagamento.objects.filter(
                    parcela__venda_id=self.pk
                ).exists():
                    errors["valor_total"] = (
                        "Os dados financeiros da venda não podem ser alterados "
                        "depois que houver pagamentos, inclusive cancelados."
                    )

        if self.primeiro_vencimento and self.quantidade_parcelas:
            try:
                _vencimento_mensal(
                    self.primeiro_vencimento,
                    self.quantidade_parcelas - 1,
                )
            except ValidationError as error:
                errors.update(error.message_dict)

        if errors:
            raise ValidationError(errors)

    def _valor_parcela_centavos(self, numero):
        total_centavos = _centavos(self.valor_total)
        base, resto = divmod(total_centavos, self.quantidade_parcelas)
        if numero == self.quantidade_parcelas:
            return base + resto
        return base

    def _vencimento_parcela(self, numero):
        return _vencimento_mensal(self.primeiro_vencimento, numero - 1)

    @transaction.atomic
    def save(self, *args, **kwargs):
        criando = self._state.adding
        anterior = None
        plano_alterado = False
        if not criando:
            anterior = type(self)._base_manager.get(pk=self.pk)
            plano_alterado = any(
                getattr(anterior, campo) != getattr(self, campo)
                for campo in (
                    "data_venda",
                    "valor_total",
                    "quantidade_parcelas",
                    "primeiro_vencimento",
                )
            )

        self.full_clean()
        update_fields = kwargs.get("update_fields")
        if plano_alterado and update_fields is not None:
            kwargs["update_fields"] = set(update_fields) | {
                "data_venda",
                "valor_total",
                "quantidade_parcelas",
                "primeiro_vencimento",
                "atualizado_em",
            }

        resultado = super().save(*args, **kwargs)
        if criando or plano_alterado:
            if plano_alterado:
                self.parcelas.all().delete()
            self._criar_parcelas()
        return resultado

    def _criar_parcelas(self):
        lotes = []
        total = self.quantidade_parcelas
        for numero in range(1, total + 1):
            lotes.append(
                Parcela(
                    venda=self,
                    numero=numero,
                    valor_original=_valor_de_centavos(
                        self._valor_parcela_centavos(numero)
                    ),
                    vencimento=self._vencimento_parcela(numero),
                )
            )
            if len(lotes) == 500:
                Parcela.objects.bulk_create(lotes)
                lotes = []
        if lotes:
            Parcela.objects.bulk_create(lotes)

    @property
    def saldo_total(self):
        return sum(
            (parcela.saldo for parcela in self.parcelas.all()),
            ZERO,
        )

    @property
    def situacao(self):
        parcelas = list(self.parcelas.all())
        if not parcelas:
            return "em_aberto"
        if all(parcela.saldo == ZERO for parcela in parcelas):
            return "quitada"
        if any(parcela.situacao == Parcela.SITUACAO_VENCIDA for parcela in parcelas):
            return "vencida"
        if any(parcela.total_pago > ZERO for parcela in parcelas):
            return "parcial"
        return "em_aberto"

    def delete(self, *args, **kwargs):
        raise ProtectedError(
            "Vendas são registros históricos e não podem ser excluídas.",
            [self],
        )


class Parcela(models.Model):
    SITUACAO_PENDENTE = "pendente"
    SITUACAO_PARCIAL = "parcial"
    SITUACAO_PAGA = "paga"
    SITUACAO_VENCIDA = "vencida"

    venda = models.ForeignKey(
        Venda,
        on_delete=models.PROTECT,
        related_name="parcelas",
    )
    numero = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    valor_original = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(CENTAVO)],
    )
    vencimento = models.DateField()
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(numero__gt=0),
                name="parcela_numero_positivo",
            ),
            models.CheckConstraint(
                condition=Q(valor_original__gt=0),
                name="parcela_valor_original_positivo",
            ),
            models.UniqueConstraint(
                fields=("venda", "numero"),
                name="parcela_numero_unico_por_venda",
            ),
        ]
        ordering = ("venda_id", "numero")

    def __str__(self):
        return f"Parcela {self.numero} da venda {self.venda_id}"

    def clean(self):
        errors = {}
        if self.venda_id and self.numero:
            venda = Venda.objects.filter(pk=self.venda_id).first()
            if venda and self.numero > venda.quantidade_parcelas:
                errors["numero"] = (
                    "O número da parcela excede a quantidade definida na venda."
                )
            elif venda:
                if self.valor_original is not None:
                    valor_esperado = _valor_de_centavos(
                        venda._valor_parcela_centavos(self.numero)
                    )
                    if self.valor_original != valor_esperado:
                        errors["valor_original"] = (
                            "O valor deve corresponder ao plano de parcelas da venda."
                        )
                vencimento_esperado = venda._vencimento_parcela(self.numero)
                if self.vencimento != vencimento_esperado:
                    errors["vencimento"] = (
                        "O vencimento deve corresponder ao plano de parcelas da venda."
                    )

        if self.pk:
            anterior = type(self)._base_manager.filter(pk=self.pk).first()
            if anterior and any(
                getattr(anterior, campo) != getattr(self, campo)
                for campo in ("venda_id", "numero", "valor_original", "vencimento")
            ):
                errors["venda"] = (
                    "Os dados da parcela só podem ser alterados pelo plano da venda."
                )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    @property
    def total_pago(self):
        if not self.pk:
            return ZERO
        total = self.pagamentos.filter(
            status=Pagamento.STATUS_VALIDO
        ).aggregate(total=Sum("valor"))["total"]
        return total or ZERO

    @property
    def saldo(self):
        if self.valor_original is None:
            return ZERO
        return self.valor_original - self.total_pago

    @property
    def situacao(self):
        if self.saldo == ZERO:
            return self.SITUACAO_PAGA
        if self.vencimento < timezone.localdate():
            return self.SITUACAO_VENCIDA
        if self.total_pago > ZERO:
            return self.SITUACAO_PARCIAL
        return self.SITUACAO_PENDENTE


class Pagamento(models.Model):
    STATUS_VALIDO = "valido"
    STATUS_CANCELADO = "cancelado"
    STATUS_CHOICES = (
        (STATUS_VALIDO, "Válido"),
        (STATUS_CANCELADO, "Cancelado"),
    )

    parcela = models.ForeignKey(
        Parcela,
        on_delete=models.PROTECT,
        related_name="pagamentos",
    )
    valor = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(CENTAVO)],
    )
    data_pagamento = models.DateField(default=timezone.localdate)
    status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        default=STATUS_VALIDO,
    )
    criado_em = models.DateTimeField(auto_now_add=True)
    cancelado_em = models.DateTimeField(null=True, blank=True)
    motivo_cancelamento = models.TextField(blank=True)
    cancelado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pagamentos_cancelados",
    )

    objects = HistoricoFinanceiroManager()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(valor__gt=0),
                name="pagamento_valor_positivo",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status="valido",
                        cancelado_em__isnull=True,
                        motivo_cancelamento="",
                        cancelado_por__isnull=True,
                    )
                    | (
                        Q(
                            status="cancelado",
                            cancelado_em__isnull=False,
                        )
                        & ~Q(motivo_cancelamento="")
                    )
                ),
                name="pagamento_cancelamento_consistente",
            ),
        ]
        ordering = ("-data_pagamento", "-pk")

    def __str__(self):
        return f"Pagamento de R$ {self.valor} na parcela {self.parcela_id}"

    def clean(self):
        errors = {}
        motivo = (self.motivo_cancelamento or "").strip()
        if self.data_pagamento and self.data_pagamento > timezone.localdate():
            errors["data_pagamento"] = (
                "A data do pagamento não pode estar no futuro."
            )

        if self.status == self.STATUS_VALIDO:
            if self.cancelado_em or motivo or self.cancelado_por_id:
                errors["status"] = (
                    "Um pagamento válido não pode conter dados de cancelamento."
                )
        elif self.status == self.STATUS_CANCELADO:
            if not self.cancelado_em:
                errors["cancelado_em"] = (
                    "Informe a data e hora do cancelamento."
                )
            if not motivo:
                errors["motivo_cancelamento"] = (
                    "Informe o motivo do cancelamento."
                )
        else:
            errors["status"] = "Situação de pagamento inválida."

        if self._state.adding and self.status != self.STATUS_VALIDO:
            errors["status"] = (
                "Um pagamento deve ser registrado como válido e cancelado depois."
            )

        parcela = (
            Parcela.objects.filter(pk=self.parcela_id).first()
            if self.parcela_id
            else None
        )
        if (
            self.status == self.STATUS_VALIDO
            and parcela
            and self.valor is not None
        ):
            pagamentos = parcela.pagamentos.filter(
                status=self.STATUS_VALIDO
            )
            if self.pk:
                pagamentos = pagamentos.exclude(pk=self.pk)
            total_pago = pagamentos.aggregate(total=Sum("valor"))["total"] or ZERO
            saldo_disponivel = parcela.valor_original - total_pago
            if self.valor > saldo_disponivel:
                errors["valor"] = (
                    "O pagamento não pode ultrapassar o saldo restante da parcela."
                )

        if errors:
            raise ValidationError(errors)

    @transaction.atomic
    def save(self, *args, _cancelamento_controlado=False, **kwargs):
        criando = self._state.adding
        anterior = None

        if criando:
            if self.parcela_id:
                Parcela.objects.select_for_update().get(pk=self.parcela_id)
        else:
            anterior = type(self).objects.select_for_update().get(pk=self.pk)
            campos_imutaveis = ("parcela_id", "valor", "data_pagamento")
            if any(
                getattr(anterior, campo) != getattr(self, campo)
                for campo in campos_imutaveis
            ):
                raise ValidationError(
                    "Um pagamento registrado não pode ser editado."
                )

            cancelando = (
                anterior.status == self.STATUS_VALIDO
                and self.status == self.STATUS_CANCELADO
            )
            if cancelando != _cancelamento_controlado:
                raise ValidationError(
                    "Use a operação de cancelamento para preservar o histórico."
                )
            if anterior.status == self.STATUS_CANCELADO:
                raise ValidationError("Um pagamento cancelado não pode ser alterado.")

        self.full_clean()
        return super().save(*args, **kwargs)

    @transaction.atomic
    def cancelar(self, motivo, usuario=None):
        if not self.pk:
            raise ValidationError("Salve o pagamento antes de cancelá-lo.")

        motivo = (motivo or "").strip()
        if not motivo:
            raise ValidationError(
                {"motivo_cancelamento": "Informe o motivo do cancelamento."}
            )

        Parcela.objects.select_for_update().get(pk=self.parcela_id)
        pagamento = type(self).objects.select_for_update().get(pk=self.pk)
        if pagamento.status != self.STATUS_VALIDO:
            raise ValidationError("Somente pagamentos válidos podem ser cancelados.")

        pagamento.status = self.STATUS_CANCELADO
        pagamento.cancelado_em = timezone.now()
        pagamento.motivo_cancelamento = motivo
        pagamento.cancelado_por = usuario
        pagamento.save(
            _cancelamento_controlado=True,
            update_fields={
                "status",
                "cancelado_em",
                "motivo_cancelamento",
                "cancelado_por",
            },
        )
        self.refresh_from_db()

    def delete(self, *args, **kwargs):
        raise ProtectedError(
            "Pagamentos são registros históricos e não podem ser excluídos.",
            [self],
        )

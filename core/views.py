from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.db.models import DecimalField, F, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from core.forms import ClienteForm, PagamentoForm, VendaForm
from core.models import Cliente, Pagamento, Parcela, Venda


_SITUACOES_VENDA = {
    "em_aberto": ("Em aberto", "neutral"),
    "parcial": ("Parcial", "warning"),
    "vencida": ("Vencida", "danger"),
    "quitada": ("Quitada", "success"),
}
_SITUACOES_PARCELA = {
    "pendente": ("Pendente", "neutral"),
    "parcial": ("Parcial", "warning"),
    "vencida": ("Vencida", "danger"),
    "paga": ("Paga", "success"),
}
_STATUS_PAGAMENTO = {
    Pagamento.STATUS_VALIDO: ("Válido", "success"),
    Pagamento.STATUS_CANCELADO: ("Cancelado", "neutral"),
}


def _anotar_situacao(registro, situacoes):
    registro.situacao_label, registro.status_style = situacoes.get(
        registro.situacao,
        ("—", "neutral"),
    )


def _render_page(request, template_name, active_page, **context):
    context.update({
        "active_page": active_page,
        "navigation": {
            "dashboard": reverse("dashboard"),
            "clientes": reverse("clientes_lista"),
            "vendas": reverse("vendas_lista"),
            "pagamentos": reverse("pagamentos_lista"),
            "inadimplencia": reverse("inadimplencia_lista"),
        },
        "actions": {
            "cliente_create": reverse("cliente_criar"),
            "venda_create": reverse("venda_criar"),
            "pagamento_create": reverse("pagamento_criar"),
        },
    })
    return render(request, template_name, context)


def _parcelas_com_saldo():
    return Parcela.objects.select_related("venda__cliente").annotate(
        total_pago_valido=Coalesce(
            Sum(
                "pagamentos__valor",
                filter=Q(pagamentos__status=Pagamento.STATUS_VALIDO),
            ),
            Value(Decimal("0.00")),
            output_field=DecimalField(max_digits=12, decimal_places=2),
        )
    ).annotate(saldo_em_aberto=F("valor_original") - F("total_pago_valido"))


@login_required
def dashboard(request):
    hoje = timezone.localdate()
    parcelas = _parcelas_com_saldo()
    receivable_total = parcelas.filter(
        saldo_em_aberto__gt=Decimal("0.00")
    ).aggregate(
        total=Coalesce(
            Sum("saldo_em_aberto"),
            Value(Decimal("0.00")),
            output_field=DecimalField(max_digits=12, decimal_places=2),
        )
    )["total"]
    payments_total = Pagamento.objects.filter(
        status=Pagamento.STATUS_VALIDO
    ).aggregate(
        total=Coalesce(
            Sum("valor"),
            Value(Decimal("0.00")),
            output_field=DecimalField(max_digits=12, decimal_places=2),
        )
    )["total"]
    overdue_clients = (
        parcelas.filter(
            vencimento__lt=hoje,
            saldo_em_aberto__gt=Decimal("0.00"),
        )
        .values("venda__cliente_id")
        .distinct()
        .count()
    )

    vendas_recentes = list(
        Venda.objects.select_related("cliente").order_by("-criado_em", "-pk")[:5]
    )
    vendas_por_id = {venda.pk: [] for venda in vendas_recentes}
    for parcela in parcelas.filter(venda_id__in=vendas_por_id):
        vendas_por_id[parcela.venda_id].append(parcela)

    movements = []
    for venda in vendas_recentes:
        parcelas_venda = vendas_por_id[venda.pk]
        if parcelas_venda and all(
            parcela.saldo_em_aberto == Decimal("0.00")
            for parcela in parcelas_venda
        ):
            situacao = "quitada"
        elif any(
            parcela.vencimento < hoje
            and parcela.saldo_em_aberto > Decimal("0.00")
            for parcela in parcelas_venda
        ):
            situacao = "vencida"
        elif any(
            parcela.total_pago_valido > Decimal("0.00")
            for parcela in parcelas_venda
        ):
            situacao = "parcial"
        else:
            situacao = "em_aberto"
        status, status_style = _SITUACOES_VENDA[situacao]
        movements.append({
            "kind": "venda",
            "label": f"Venda #{venda.pk}",
            "client_name": venda.cliente.nome,
            "date": venda.data_venda,
            "amount": venda.valor_total,
            "status": status,
            "status_style": status_style,
            "registered_at": venda.criado_em,
            "id": venda.pk,
        })

    pagamentos_recentes = Pagamento.objects.select_related(
        "parcela__venda__cliente"
    ).order_by("-criado_em", "-pk")[:5]
    for pagamento in pagamentos_recentes:
        status, status_style = _STATUS_PAGAMENTO.get(
            pagamento.status,
            ("—", "neutral"),
        )
        movements.append({
            "kind": "pagamento",
            "label": f"Pagamento #{pagamento.pk}",
            "client_name": pagamento.parcela.venda.cliente.nome,
            "date": pagamento.data_pagamento,
            "amount": pagamento.valor,
            "status": status,
            "status_style": status_style,
            "registered_at": pagamento.criado_em,
            "id": pagamento.pk,
        })

    movements = sorted(
        movements,
        key=lambda movement: (movement["registered_at"], movement["id"]),
        reverse=True,
    )[:5]
    for movement in movements:
        del movement["registered_at"]
        del movement["id"]

    return _render_page(
        request,
        "dashboard.html",
        "dashboard",
        metrics={
            "client_count": Cliente.objects.count(),
            "receivable_total": receivable_total,
            "payments_total": payments_total,
            "overdue_clients": overdue_clients,
        },
        movements=movements,
    )


@login_required
def clientes_lista(request):
    query = request.GET.get("q", "").strip()
    clients = Cliente.objects.all()
    if query:
        clients = clients.filter(
            Q(nome__icontains=query)
            | Q(telefone__icontains=query)
            | Q(endereco__icontains=query)
        )

    return _render_page(
        request,
        "clientes/lista.html",
        "clientes",
        clients=clients.order_by("nome", "pk"),
        query=query,
        create_url=reverse("cliente_criar"),
    )


@login_required
@permission_required("core.add_cliente", raise_exception=True)
@require_http_methods(["GET", "POST"])
def cliente_criar(request):
    if request.method == "POST":
        form = ClienteForm(request.POST)
        if form.is_valid():
            cliente = form.save()
            messages.success(request, f'Cliente "{cliente.nome}" cadastrado com sucesso.')
            return redirect("clientes_lista")
        messages.error(request, "Não foi possível cadastrar o cliente. Confira os campos.")
    else:
        form = ClienteForm()

    return _render_page(
        request,
        "clientes/formulario.html",
        "clientes",
        form=form,
        page_title="Cadastrar cliente",
        list_url=reverse("clientes_lista"),
        cancel_url=reverse("clientes_lista"),
    )


@login_required
def cliente_detalhes(request, pk):
    cliente = get_object_or_404(Cliente, pk=pk)
    return _render_page(
        request,
        "clientes/detalhes.html",
        "clientes",
        cliente=cliente,
        edit_url=reverse("cliente_editar", args=(cliente.pk,)),
        list_url=reverse("clientes_lista"),
    )


@login_required
@permission_required("core.change_cliente", raise_exception=True)
@require_http_methods(["GET", "POST"])
def cliente_editar(request, pk):
    cliente = get_object_or_404(Cliente, pk=pk)
    if request.method == "POST":
        form = ClienteForm(request.POST, instance=cliente)
        if form.is_valid():
            cliente = form.save()
            messages.success(request, f'Cadastro de "{cliente.nome}" atualizado com sucesso.')
            return redirect("cliente_detalhes", pk=cliente.pk)
        messages.error(request, "Não foi possível atualizar o cliente. Confira os campos.")
    else:
        form = ClienteForm(instance=cliente)

    return _render_page(
        request,
        "clientes/formulario.html",
        "clientes",
        form=form,
        cliente=cliente,
        page_title="Editar cliente",
        list_url=reverse("clientes_lista"),
        cancel_url=reverse("cliente_detalhes", args=(cliente.pk,)),
    )


@login_required
@permission_required("core.delete_cliente", raise_exception=True)
@require_POST
def cliente_excluir(request, pk):
    cliente = get_object_or_404(Cliente, pk=pk)
    tinha_vendas = cliente.vendas.exists()
    nome = cliente.nome
    cliente.delete()

    if tinha_vendas:
        messages.success(
            request,
            f'Cliente "{nome}" desativado. O histórico de vendas foi preservado.',
        )
    else:
        messages.success(request, f'Cliente "{nome}" excluído com sucesso.')
    return redirect("clientes_lista")


@login_required
def vendas_lista(request):
    vendas = Venda.objects.select_related("cliente").order_by("-data_venda", "-pk")
    for venda in vendas:
        venda.saldo_devedor = venda.saldo_total
        venda.valor_pago = venda.valor_total - venda.saldo_devedor
        _anotar_situacao(venda, _SITUACOES_VENDA)

    return _render_page(
        request,
        "vendas/lista.html",
        "vendas",
        vendas=vendas,
        create_url=reverse("venda_criar"),
    )


@login_required
@permission_required("core.add_venda", raise_exception=True)
@require_http_methods(["GET", "POST"])
def venda_criar(request):
    if request.method == "POST":
        form = VendaForm(request.POST)
        if form.is_valid():
            venda = form.save()
            messages.success(
                request,
                f"Venda registrada com {venda.quantidade_parcelas} parcela(s).",
            )
            return redirect("venda_detalhes", pk=venda.pk)
        messages.error(request, "Não foi possível registrar a venda. Confira os campos.")
    else:
        form = VendaForm()

    return _render_page(
        request,
        "vendas/formulario.html",
        "vendas",
        form=form,
        page_title="Registrar venda",
        cancel_url=reverse("vendas_lista"),
    )


@login_required
def venda_detalhes(request, pk):
    venda = get_object_or_404(
        Venda.objects.select_related("cliente"),
        pk=pk,
    )
    venda.saldo_devedor = venda.saldo_total
    venda.valor_pago = venda.valor_total - venda.saldo_devedor
    _anotar_situacao(venda, _SITUACOES_VENDA)

    parcelas = venda.parcelas.all()
    for parcela in parcelas:
        parcela.valor_pago = parcela.total_pago
        parcela.saldo_restante = parcela.valor_original - parcela.valor_pago
        _anotar_situacao(parcela, _SITUACOES_PARCELA)

    return _render_page(
        request,
        "vendas/detalhes.html",
        "vendas",
        venda=venda,
        parcelas=parcelas,
        list_url=reverse("vendas_lista"),
    )


@login_required
def pagamentos_lista(request):
    pagamentos = Pagamento.objects.select_related(
        "parcela__venda__cliente"
    ).order_by("-data_pagamento", "-pk")
    for pagamento in pagamentos:
        pagamento.status_label, pagamento.status_style = _STATUS_PAGAMENTO.get(
            pagamento.status,
            ("—", "neutral"),
        )

    return _render_page(
        request,
        "pagamentos/lista.html",
        "pagamentos",
        pagamentos=pagamentos,
        create_url=reverse("pagamento_criar"),
    )


@login_required
@permission_required("core.add_pagamento", raise_exception=True)
@require_http_methods(["GET", "POST"])
def pagamento_criar(request):
    if request.method == "POST":
        form = PagamentoForm(request.POST)
        if form.is_valid():
            pagamento = form.save()
            messages.success(
                request,
                "Pagamento registrado com sucesso.",
            )
            return redirect("pagamentos_lista")
        messages.error(
            request,
            "Não foi possível registrar o pagamento. Confira a parcela e o valor.",
        )
    else:
        form = PagamentoForm()

    return _render_page(
        request,
        "pagamentos/formulario.html",
        "pagamentos",
        form=form,
        page_title="Registrar pagamento",
        cancel_url=reverse("pagamentos_lista"),
    )


@login_required
def inadimplencia_lista(request):
    hoje = timezone.localdate()
    atrasos = list(
        _parcelas_com_saldo()
        .filter(
            vencimento__lt=hoje,
            saldo_em_aberto__gt=Decimal("0.00"),
        )
        .order_by("vencimento", "venda__cliente__nome", "venda_id", "numero")
    )
    for parcela in atrasos:
        parcela.dias_atraso = (hoje - parcela.vencimento).days

    return _render_page(
        request,
        "inadimplencia/lista.html",
        "inadimplencia",
        atrasos=atrasos,
        clientes_inadimplentes_count=len(
            {parcela.venda.cliente_id for parcela in atrasos}
        ),
    )

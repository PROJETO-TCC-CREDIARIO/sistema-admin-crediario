from django.contrib import messages
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from core.forms import ClienteForm
from core.models import Cliente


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
            "venda_create": None,
            "pagamento_create": None,
        },
    })
    return render(request, template_name, context)


def dashboard(request):
    return _render_page(
        request,
        "dashboard.html",
        "dashboard",
        metrics={
            "client_count": None,
            "receivable_total": None,
            "payments_total": None,
            "overdue_clients": None,
        },
        movements=[],
    )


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


def vendas_lista(request):
    return _render_page(
        request, "vendas/lista.html", "vendas", vendas=[]
    )


def pagamentos_lista(request):
    return _render_page(
        request, "pagamentos/lista.html", "pagamentos", pagamentos=[]
    )


def inadimplencia_lista(request):
    return _render_page(
        request, "inadimplencia/lista.html", "inadimplencia", atrasos=[]
    )

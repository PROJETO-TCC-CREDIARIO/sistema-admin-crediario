from django.shortcuts import render
from django.urls import reverse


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
            "cliente_create": None,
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
    return _render_page(
        request,
        "clientes/lista.html",
        "clientes",
        clients=[],
        query=request.GET.get("q", ""),
    )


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

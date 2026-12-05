"""
URL configuration for crediario project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.auth.views import LoginView, LogoutView
from django.urls import path

from core import views

urlpatterns = [
    path(
        'login/',
        LoginView.as_view(template_name='registration/login.html'),
        name='login',
    ),
    path(
        'logout/',
        LogoutView.as_view(next_page='login'),
        name='logout',
    ),
    path('', views.dashboard, name='dashboard'),
    path('clientes/', views.clientes_lista, name='clientes_lista'),
    path('clientes/novo/', views.cliente_criar, name='cliente_criar'),
    path('clientes/<int:pk>/', views.cliente_detalhes, name='cliente_detalhes'),
    path('clientes/<int:pk>/editar/', views.cliente_editar, name='cliente_editar'),
    path('clientes/<int:pk>/excluir/', views.cliente_excluir, name='cliente_excluir'),
    path('vendas/', views.vendas_lista, name='vendas_lista'),
    path('vendas/nova/', views.venda_criar, name='venda_criar'),
    path('vendas/<int:pk>/', views.venda_detalhes, name='venda_detalhes'),
    path('pagamentos/', views.pagamentos_lista, name='pagamentos_lista'),
    path('pagamentos/novo/', views.pagamento_criar, name='pagamento_criar'),
    path('inadimplencia/', views.inadimplencia_lista, name='inadimplencia_lista'),
    path('admin/', admin.site.urls),
]

if settings.DEBUG:
    urlpatterns += static(
        settings.STATIC_URL,
        document_root=settings.STATICFILES_DIRS[0],
    )

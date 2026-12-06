# Sistema de Administração de Crediário

Aplicação Django para administrar clientes, vendas a prazo, parcelas,
pagamentos e inadimplência. A interface e as regras do sistema estão em
português; os dados locais usam SQLite.

## Requisitos

- Python 3.13 (versão validada neste projeto).
- PowerShell no Windows ou um shell equivalente.

## Instalação e execução local

No PowerShell, na pasta do projeto:

```powershell
py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Gere uma chave secreta:

```powershell
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

Copie o valor gerado para `SECRET_KEY` no `.env`. Não compartilhe nem versione
esse arquivo. Depois execute:

```powershell
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

A aplicação fica em `http://127.0.0.1:8000/` e o login em
`http://127.0.0.1:8000/login/`.

## Testes e verificações

```powershell
python manage.py check
python manage.py test
```

## Preparação para produção

Configure as variáveis no ambiente do provedor, sem incluir segredos no
repositório:

| Variável | Configuração de produção |
|---|---|
| `SECRET_KEY` | Chave aleatória forte, gerada para o ambiente. |
| `DEBUG` | `False`. |
| `ALLOWED_HOSTS` | Domínios reais, separados por vírgula e sem esquema. |
| `CSRF_TRUSTED_ORIGINS` | Origens HTTPS completas, separadas por vírgula. |
| `SECURE_SSL_REDIRECT` | `True`; o tráfego externo deve usar HTTPS. |
| `SESSION_COOKIE_SECURE` | `True`. |
| `CSRF_COOKIE_SECURE` | `True`. |
| `SECURE_HSTS_SECONDS` | Padrão de um ano quando `DEBUG=False`; reduza somente se necessário durante a implantação inicial. |
| `SECURE_HSTS_INCLUDE_SUBDOMAINS` | `True` somente se todos os subdomínios suportarem HTTPS. |
| `SECURE_HSTS_PRELOAD` | Ative somente após confirmar os requisitos de preload para o domínio. |
| `EMAIL_BACKEND` | `django.core.mail.backends.smtp.EmailBackend`. |
| `EMAIL_HOST`, `EMAIL_PORT` | Servidor e porta SMTP fornecidos pelo serviço de e-mail. |
| `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` | Credenciais SMTP, armazenadas como segredos no provedor. |
| `EMAIL_USE_TLS`, `EMAIL_USE_SSL` | Opções TLS/SSL fornecidas pelo serviço; não habilite ambas. |
| `DATABASE_PATH` | Opcional; caminho absoluto dentro de um volume persistente para o SQLite. |
| `USE_X_FORWARDED_PROTO` | `True` somente atrás de um proxy confiável que sobrescreva esse cabeçalho. |

`ALLOWED_HOSTS` é obrigatório com `DEBUG=False`. Não use `*` em produção.
HSTS pode manter navegadores forçados a HTTPS por longo prazo: habilite
subdomínios ou preload somente quando toda a infraestrutura correspondente
estiver pronta. Se o TLS terminar em um proxy, configure
`USE_X_FORWARDED_PROTO=True` apenas quando esse proxy substituir o cabeçalho
recebido do cliente. O `check --deploy` pode emitir avisos de HSTS enquanto
subdomínios ou preload não forem habilitados; avalie esses avisos conforme o
domínio real em vez de ativar essas opções sem validar a infraestrutura.

O SQLite requer armazenamento persistente e é apropriado para implantação
simples de instância única. Não compartilhe o mesmo arquivo entre réplicas;
para alta concorrência ou múltiplas instâncias, planeje uma migração para um
banco de dados de servidor antes da publicação.

### Publicação WSGI e arquivos estáticos

Com as variáveis de produção configuradas:

```powershell
python manage.py check --deploy
python manage.py migrate
python manage.py collectstatic --noinput
waitress-serve --listen=*:8000 crediario.wsgi:application
```

WhiteNoise serve os arquivos reunidos em `staticfiles/`; execute
`collectstatic` novamente após alterações em CSS, JavaScript ou outros
arquivos estáticos. O provedor ou proxy deve encaminhar tráfego para a porta
configurada e fornecer HTTPS.

Após criar o superusuário, crie usuários ou grupos pelo Django Admin e conceda
somente as permissões de negócio necessárias. Configure também backups
regulares do arquivo SQLite e valide a restauração antes de usar dados reais.

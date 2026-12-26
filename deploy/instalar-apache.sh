#!/usr/bin/env bash
# Publica o painel com HTTPS num servidor que já usa Apache (Debian/Ubuntu).
#
#   sudo ./deploy/instalar-apache.sh painel.suaempresa.com.br
#
# Cria dois sites novos e não altera os que já existem. Se a configuração
# do Apache não passar no teste, desfaz o que fez e não recarrega.
set -euo pipefail

DOMINIO="${1:-}"
PORTA="${PORTA:-8000}"
SITES=/etc/apache2/sites-available
RAIZ=/var/www/painel-acme
CERT="/etc/letsencrypt/live/$DOMINIO"

erro() { echo "ERRO: $*" >&2; exit 1; }

[[ "$DOMINIO" =~ ^[a-z0-9-]+(\.[a-z0-9-]+)+$ ]] || erro "informe o domínio, ex.: $0 painel.suaempresa.com.br"
[[ $EUID -eq 0 ]] || erro "rode como root"
for c in apache2ctl a2ensite a2enmod certbot curl; do
  command -v "$c" >/dev/null || erro "falta o programa: $c"
done
curl -fsS -m 10 "http://127.0.0.1:$PORTA/healthz" >/dev/null || erro "o painel não responde na porta $PORTA"
getent ahosts "$DOMINIO" >/dev/null || erro "$DOMINIO ainda não existe no DNS. Crie o registro A e espere alguns minutos."
apache2ctl configtest 2>/dev/null || erro "a configuração atual do Apache já tem erro; corrija antes (apache2ctl configtest)"

ativar() { # nome do site
  a2ensite -q "$1" >/dev/null
  if ! apache2ctl configtest; then
    a2dissite -q "$1" >/dev/null
    erro "configuração recusada pelo Apache; o site $1 foi desativado e nada mudou"
  fi
  systemctl reload apache2
}

a2enmod -q ssl proxy proxy_http headers >/dev/null
mkdir -p "$RAIZ/.well-known/acme-challenge"

cat > "$SITES/painel-http.conf" <<CONF
<VirtualHost *:80>
    ServerName $DOMINIO
    Alias /.well-known/acme-challenge/ $RAIZ/.well-known/acme-challenge/
    <Directory $RAIZ>
        Require all granted
    </Directory>
    RedirectMatch 301 ^/(?!\.well-known/acme-challenge/)(.*)\$ https://$DOMINIO/\$1
</VirtualHost>
CONF
ativar painel-http

if [[ ! -f "$CERT/fullchain.pem" ]]; then
  certbot certonly --webroot -w "$RAIZ" -d "$DOMINIO" --deploy-hook "systemctl reload apache2"
fi

cat > "$SITES/painel-https.conf" <<CONF
<VirtualHost *:443>
    ServerName $DOMINIO

    SSLEngine on
    SSLProtocol -all +TLSv1.2
    SSLCertificateFile $CERT/fullchain.pem
    SSLCertificateKeyFile $CERT/privkey.pem

    ProxyRequests Off
    ProxyPass / http://127.0.0.1:$PORTA/
    ProxyPassReverse / http://127.0.0.1:$PORTA/
    RequestHeader set X-Forwarded-Proto "https"

    Header always set Strict-Transport-Security "max-age=31536000"
    Header always set X-Frame-Options "DENY"
    Header always set X-Content-Type-Options "nosniff"
    Header always set Referrer-Policy "same-origin"
</VirtualHost>
CONF
ativar painel-https

sleep 2
if curl -fsS -m 10 "https://$DOMINIO/healthz" | grep -q ultimo_tick; then
  echo "Pronto: https://$DOMINIO"
else
  erro "o site foi criado, mas https://$DOMINIO não mostrou o painel; veja: apache2ctl -S"
fi

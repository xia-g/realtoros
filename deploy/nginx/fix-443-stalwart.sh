#!/usr/bin/env bash
# Restore the mail.spcnn.ru front door: nginx owns :443 and proxies to Stalwart.
#
# Situation this fixes (2026-12-12): Stalwart was switched to listen on :443, so
# nginx cannot bind it, and nginx is additionally blocked from starting at all by
# a dangling sites-enabled symlink for t.spcnn.ru.
#
# Run as root, AFTER moving Stalwart's HTTP listener back to 127.0.0.1:18080
# (Stalwart admin UI: Settings → Server → listeners → HTTP, or `stalwart -o`
# console). Nothing here touches Stalwart's mail ports (25/465/993).
set -euo pipefail

echo "== 1. drop the dangling t.spcnn.ru symlink (keep a note) =="
if [ -L /etc/nginx/sites-enabled/t.spcnn.ru.conf ] && [ ! -e /etc/nginx/sites-enabled/t.spcnn.ru.conf ]; then
  rm -v /etc/nginx/sites-enabled/t.spcnn.ru.conf
fi

echo "== 2. who holds :443? =="
ss -ltnp 'sport = :443' || true

echo "== 3. nginx -t =="
nginx -t

echo "== 4. start nginx =="
systemctl start nginx
systemctl is-active nginx

echo "== 5. mail.spcnn.ru through nginx (expect 200/302 from Stalwart) =="
curl -sk -o /dev/null -w 'mail=%{http_code}\n' https://127.0.0.1/ -H 'Host: mail.spcnn.ru'

echo "== 6. panel through nginx =="
curl -sk -o /dev/null -w 'setup=%{http_code}\n' https://127.0.0.1/setup/ -H 'Host: ai.spcnn.ru'

echo "== 7. certificates that are already expired =="
for d in ai.spcnn.ru spcnn.ru; do
  end=$(openssl x509 -in "/etc/letsencrypt/live/$d/cert.pem" -noout -enddate 2>/dev/null || true)
  echo "$d: ${end:-no cert}"
done
echo "renew with: certbot renew --cert-name ai.spcnn.ru --force-renewal && certbot renew --cert-name spcnn.ru --force-renewal && systemctl reload nginx"

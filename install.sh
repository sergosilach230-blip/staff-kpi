#!/usr/bin/env bash
# Установка сайта «Штрафы и КПД» одной командой. Повторный запуск обновляет сайт, данные и пароли сохраняются.
set -euo pipefail
REPO="https://github.com/sergosilach230-blip/staff-kpi.git"
DIR="/opt/staff-kpi"
IG="/opt/instagram-autopilot"
main() {
[ "$(id -u)" -eq 0 ] || { echo "Запустите от root (через sudo)"; exit 1; }
echo "==> Проверяю git и Docker…"
command -v git >/dev/null || { apt-get update -y && apt-get install -y git curl; }
command -v docker >/dev/null || curl -fsSL https://get.docker.com | sh
systemctl enable --now docker >/dev/null 2>&1 || true

MODE=own
if [ -n "$(docker ps -q --filter label=com.docker.compose.project=instagram-autopilot --filter label=com.docker.compose.service=caddy)" ]; then
  MODE=shared
elif [ ! -d "$DIR" ] && ss -ltnH '( sport = :80 or sport = :443 )' | grep -q .; then
  echo "Порт 80 или 443 занят другой программой. Ничего не менял. Покажите Claude этот текст:"; ss -ltnp '( sport = :80 or sport = :443 )'; exit 1
fi
if [ "$MODE" = shared ] && [ -f "$IG/docker-compose.override.yml" ] && ! grep -q staff-kpi "$IG/docker-compose.override.yml"; then
  echo "В $IG уже есть свой docker-compose.override.yml. Ничего не менял, покажите это Claude."; exit 1
fi

echo "==> Скачиваю сайт…"
if [ -d "$DIR/.git" ]; then git -C "$DIR" pull --ff-only; else git clone -q "$REPO" "$DIR"; fi
cd "$DIR"
rnd() { od -An -N64 -tx1 /dev/urandom | tr -d ' \n' | cut -c1-"$1"; }
if [ ! -f .env ]; then
  IP=$(curl -4fsS https://api.ipify.org)
  ( umask 077; cat > .env <<EOF
DOMAIN=kpi.${IP//./-}.sslip.io
OWNER_PASSWORD=$(rnd 12)
BOSS_PASSWORD=$(rnd 12)
SECRET=$(rnd 64)
TIMEZONE=Asia/Tashkent
STAFF=${STAFF:-}
EOF
  )
fi
get() { grep "^$1=" .env | cut -d= -f2-; }
SITE="$(get DOMAIN) {
	reverse_proxy staffkpi:8000
}"
if [ "$MODE" = shared ]; then
  # Общий вход с Instagram-приложением: его файлы не меняем, добавляем рядом свою настройку
  printf 'import /etc/caddy/autopilot.Caddyfile\n\n%s\n' "$SITE" > Caddyfile
  cat > docker-compose.override.yml <<'EOF'
networks:
  default:
    name: instagram-autopilot_default
    external: true
EOF
  cat > "$IG/docker-compose.override.yml" <<'EOF'
# Добавлено сайтом staff-kpi: второй адрес на том же сервере
services:
  caddy:
    volumes:
      - /opt/staff-kpi/Caddyfile:/etc/caddy/Caddyfile
      - ./Caddyfile:/etc/caddy/autopilot.Caddyfile
EOF
else
  printf '%s\n' "$SITE" > Caddyfile
  cat > docker-compose.override.yml <<'EOF'
services:
  caddy:
    image: caddy:2
    ports: ["80:80", "443:443"]
    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile
      - caddy_data:/data
    restart: always
volumes:
  caddy_data:
EOF
fi
echo "==> Запускаю…"
docker compose up -d --build
if [ "$MODE" = shared ]; then ( cd "$IG" && docker compose up -d --no-deps caddy ); fi

echo "==> Жду, пока сайт откроется…"
URL="https://$(get DOMAIN)"; OK=нет
for _ in $(seq 30); do if curl -fsS -o /dev/null "$URL" 2>/dev/null; then OK=да; break; fi; sleep 3; done
[ "$OK" = да ] || echo "Сайт пока не ответил. Подождите пару минут и откройте адрес. Если не откроется, покажите этот экран Claude."
cat <<EOF

=============================================
  Сайт:                $URL
  Ваш пароль:          $(get OWNER_PASSWORD)
  Пароль руководителя: $(get BOSS_PASSWORD)
=============================================
EOF
}
main </dev/null

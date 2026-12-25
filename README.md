# Штрафы и КПД

Сайт для учёта сотрудников: задачи на день, штрафы, бонусы, КПД и выплата за месяц.

- Входят двое: владелец и руководитель, у каждого свой пароль.
- У сотрудника может быть личная ссылка: он отмечает свои задачи за сегодня, видит свои штрафы и бонусы, правила и трафик, но не оклады.
- База хранится на сервере в `/opt/staff-kpi/data`, копии за 14 дней лежат в `data/backup`.

Установка и обновление (под root):

    curl -fsSL https://raw.githubusercontent.com/sergosilach230-blip/staff-kpi/main/install.sh | bash

Пароли лежат в `/opt/staff-kpi/.env`. После изменения: `cd /opt/staff-kpi && docker compose up -d`.
Если рядом стоит instagram-autopilot, сайт использует его Caddy через `docker-compose.override.yml`.

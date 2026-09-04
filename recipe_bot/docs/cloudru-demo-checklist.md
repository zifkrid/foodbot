# Чек-лист демонстрации FoodBot в Cloud.ru

## До встречи

- [ ] Бюджет/лимит Cloud.ru настроен.
- [ ] У bastion извне открыт только TCP `22`; password/root login выключены, key-only вход и UFW rate limiting проверены.
- [ ] Для каждого рабочего устройства используется отдельный публичный SSH-ключ; потерянные ключи удалены.
- [ ] После hardening выполнены `sshd -t` и успешный вход во второй SSH-сессии.
- [ ] `terraform validate` и `terraform plan` успешны.
- [ ] State скопирован в versioned backup bucket.
- [ ] `scripts/preflight.sh` прошел Telegram, PostgreSQL, S3 и LLM.
- [ ] `docker compose ps` показывает healthy.
- [ ] В логах нет токенов, ключей и полного `DATABASE_URL`.
- [ ] Подготовлены одно фото рецепта и один PDF.

## Сценарий на 5–10 минут

1. За 30 секунд покажите схему: persistent bastion → private VM → PostgreSQL/S3, наружу только SNAT.
2. Покажите Terraform resources и объясните, почему bootstrap VPC/bastion вне state.
3. Выполните `terraform output ssh_proxyjump_command` и войдите на private VM.
4. Покажите `docker compose ps`, healthcheck и последние логи.
5. В Telegram загрузите рецепт, подтвердите черновик и сформируйте список покупок.
6. Покажите новый объект в private S3 и строку в PostgreSQL.
7. Объясните гибрид: локальный OCR → LLM intermediary → validated structure; при ошибке LLM — local parser.
8. Покажите `preflight.sh`: Telegram проверяется первым из-за риска ограничений в РФ.
9. Покажите state-backup command и destroy plan без bootstrap-ресурсов.

## Архитектурные компромиссы, которые стоит назвать

- Один VM и один PostgreSQL node — осознанный cost-optimized demo, не HA production.
- Long polling устраняет входящий webhook/балансировщик, но зависит от стабильного egress к Telegram.
- S3 хранит originals, PostgreSQL — структуру и `s3://` reference; временные OCR-файлы удаляются.
- Runtime credentials создаются после apply, поэтому Terraform state не содержит bot/LLM/DB/S3 secrets.
- Отдельный bastion делает процесс независимым от ноутбука, но публичный SSH из любых сетей требует key-only auth, rate limiting, patching, контроля ключей и backup state.

## Демонстрация отказоустойчивости приложения

На короткое время укажите недоступный `OPENAI_BASE_URL`, перезапустите контейнер и загрузите рецепт. Ожидается предупреждение и результат локального parser. Затем восстановите endpoint и снова запустите `scripts/preflight.sh`.

Не имитируйте недоступность Telegram во время встречи изменением сетевых маршрутов: это может усложнить восстановление. Достаточно показать bounded `getMe` и описать gate.

## После встречи

- [ ] Сделан export/backup нужных данных.
- [ ] Рабочий versioned S3 bucket очищен.
- [ ] `terraform destroy` завершен.
- [ ] В биллинге нет app VM, disk, SNAT, PostgreSQL и рабочего bucket.
- [ ] Bastion/VPC/admin subnet/state bucket оставлены только если планируется следующий прогон.
- [ ] Временные Telegram, LLM, S3 и Cloud.ru credentials отозваны или ротированы.

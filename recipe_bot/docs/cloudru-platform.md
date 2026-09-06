# Cloud.ru Evolution: выбор сервисов и архитектура FoodBot

## Итоговый вариант

Для демонстрационного pet-проекта используется небольшой, но реалистичный контур:

```text
Инженер из любой сети → public IP bastion:22 → SSH ProxyJump → private FoodBot VM
                                              ├─ Telegram Bot API через SNAT
                                              ├─ API LLM-посредника через SNAT
                                              ├─ Managed PostgreSQL по private IP
                                              └─ Evolution Object Storage по S3 API

bastion → Terraform CLI → локальный terraform.tfstate → versioned state-backup bucket
```

Bastion, VPC, административная подсеть, его public IP и бакет резервных копий state создаются один раз вручную. Они являются bootstrap-слоем и не входят в FoodBot Terraform state. Поэтому `terraform destroy` удаляет только приложение и не лишает оператора доступа к среде.

## Почему выбраны эти сервисы

| Потребность | Сервис Evolution | Роль в проекте |
| --- | --- | --- |
| Запуск Python, OCR и Docker Compose | Виртуальная машина | Полный контроль над Tesseract/Poppler, контейнером и long polling |
| Административная точка входа | Отдельная VM-bastion | Terraform, state, логи команд и SSH ProxyJump независимо от рабочего ПК |
| Исходящий интернет без публикации приложения | Публичный SNAT-шлюз | HTTPS к Telegram и LLM; входящее соединение из интернета к app VM невозможно |
| Транзакционные данные | Managed PostgreSQL | Управляемые backup, внутренний endpoint, демонстрация PaaS |
| Фото и PDF | Evolution Object Storage | Приватный S3-совместимый бакет, versioning и квота |
| Описание инфраструктуры | Terraform provider Cloud.ru | Повторяемое создание app-слоя после ручной репетиции |

Cloud.ru Evolution предоставляет IaaS-, PaaS-, API- и Terraform-возможности. Для этого проекта Kubernetes, балансировщик и публичный IP приложения не дают полезной демонстрационной ценности. Container Apps был бы удобнее для простого контейнера, но VM лучше показывает сеть, bastion, cloud-init и эксплуатацию OCR-зависимостей.

## Минимальный demo-sizing

- Bastion: минимальный доступный flavor, Ubuntu 24.04, системный диск 10–20 ГБ.
- App VM: ориентир 2 vCPU / 4 ГБ RAM, SSD 20 ГБ. Tesseract и PDF-конвертация создают кратковременные пики CPU/RAM.
- PostgreSQL: минимальная доступная одноузловая спецификация, 10 ГБ данных, backup 14 дней.
- S3: `STANDARD`, квота 10 ГБ, versioning, удаление незавершенных multipart-upload через 7 дней.
- Один SNAT на зону. Если в bootstrap VPC уже есть подходящий SNAT, второй создать нельзя; импорт/переиспользование нужно решить до `apply`.

Цены и free tier меняются, поэтому перед созданием ресурсов нужно проверить калькулятор и настроить бюджетное уведомление. Для собеседования важнее объяснить компромисс: один узел дешевле, но это не production HA.

## Telegram API: вывод и риск

Технически Evolution подходит для Telegram-бота: Cloud.ru публикует собственные руководства по Telegram-ботам, а публичный SNAT дает VM исходящий интернет. Однако это не является гарантией доступности `api.telegram.org` с конкретного российского IP в конкретный день. Ограничения и фильтрация трафика в РФ меняются независимо от конфигурации Cloud.ru.

Риск считается открытым и проверяется только с реальной private app VM:

```bash
getent ahosts api.telegram.org
curl --fail --silent --show-error \
  --connect-timeout 5 --max-time 15 \
  "https://api.telegram.org/bot${BOT_TOKEN}/getMe"
```

Правило rollout:

1. Сначала создать сеть, SNAT и app VM.
2. Выполнить `getMe` несколько раз с app VM.
3. При недоступности остановиться до создания Managed PostgreSQL и рабочего S3-бакета в ручном сценарии; в Terraform-сценарии не выполнять полный `apply`.
4. Зафиксировать DNS, HTTP-код, время и публичный IP SNAT.
5. Варианты обхода в этот контур не включены и проектируются отдельно после подтвержденной проблемы.

## Основные риски

| Риск | Вероятность/влияние | Что сделано |
| --- | --- | --- |
| Telegram API недоступен или нестабилен с российского egress | Средняя / критическое | Telegram-first preflight, bounded timeout, блокировка rollout |
| `releases.hashicorp.com` недоступен с российского egress | Высокая / среднее | Terraform скачивается в браузере на ПК через VPN, сверяется по SHA256 и передается на bastion по SCP |
| API LLM-посредника недоступен | Средняя / небольшое | Гибридный parser автоматически откатывается на локальный |
| Один app VM и один PostgreSQL node | Средняя / среднее | Явно принят demo-компромисс, backup БД 14 дней |
| State хранится на bastion | Низкая / высокое | `chmod 600`, versioned backup после каждого apply и перед destroy |
| Случайная публикация исходных файлов | Низкая / высокое | Бакет private по умолчанию, без public ACL/policy |
| Drift из-за правок Terraform-ресурсов в UI | Средняя / среднее | После перехода на IaC app-слой меняется только Terraform |
| Секреты попадут в Git/cloud-init/state | Низкая / критическое | Runtime credentials создаются после apply и хранятся только в `.env` на VM |
| Public SSH bastion доступен из любых IPv4-сетей | Средняя / высокое | Только Ed25519 public keys, password/root login выключены, `AllowUsers deploy`, UFW rate limiting, отдельный ключ на устройство, patching и проверка логов |

## Официальные источники

- [Обзор Cloud.ru Evolution](https://cloud.ru/docs)
- [SNAT-шлюз: исходящий интернет без входящего доступа](https://cloud.ru/docs/gateways/ug/topics/guides__create-gw)
- [Managed PostgreSQL: подключение из VM в той же private subnet](https://cloud.ru/docs/paas-postgresql/ug/topics/quickstart)
- [Object Storage: быстрый старт](https://cloud.ru/docs/s3e/ug/topics/quickstart)
- [Object Storage ACL: private по умолчанию](https://cloud.ru/docs/s3e/ug/topics/security__acl.html)
- [Terraform provider Cloud.ru Evolution](https://github.com/cloud-ru/evo-terraform)
- [Полный пример VM через Terraform](https://cloud.ru/docs/terraform-evolution/ug/topics/guides/vm_create_full)

Сведения проверены 4 сентября 2026 года. Перед реальным развертыванием повторно проверьте версии провайдера, доступность сервисов и ограничения сети.

# FoodBot deployment on Cloud.ru Evolution

## Goal

Prepare FoodBot as a compact infrastructure-focused pet-project demo. The repository must support two equivalent deployment paths:

1. create and configure the infrastructure manually in the Cloud.ru Evolution console;
2. delete the manual environment and recreate it as a complete Terraform stack.

The result prioritizes reproducibility, security boundaries, and a demonstrable end-to-end recipe flow over high availability or production scale.

## Scope

The first version includes:

- one persistent Ubuntu bastion virtual machine used as the administration and Terraform host;
- one private Ubuntu virtual machine running FoodBot with Docker Compose;
- one Managed PostgreSQL cluster in the same private subnet as the VM;
- one private Object Storage bucket using the S3 API;
- a local/S3 storage abstraction in the application;
- local OCR followed by optional LLM recipe parsing through an OpenAI-compatible intermediary API;
- Alembic migrations before application startup;
- manual deployment, teardown, Terraform deployment, and verification instructions;
- connectivity preflight checks for Telegram, S3, PostgreSQL, and the LLM intermediary.

The first version does not include Kubernetes, a load balancer, HTTP ingress, a web UI, automatic scaling, multi-VM failover, a VPN/proxy for Telegram, or automatic secret creation in Terraform.

## Target architecture

```text
Telegram Bot API
       ^
       | outbound HTTPS
       |
Administrator workstation
       |
       | SSH
       v
Persistent bastion VM (public IP, Terraform CLI and local state)
       |
       | SSH ProxyJump
       v
Private Cloud.ru Evolution application VM
  Docker Compose
  +-- FoodBot (aiogram long polling)
  +-- Tesseract and Poppler
       |
       +-- private network --> Managed PostgreSQL
       |
       +-- SNAT + HTTPS ----> Object Storage (S3)
       |
       +-- SNAT + HTTPS ----> Telegram and OpenAI-compatible LLM intermediary
```

The bot uses Telegram long polling, so it does not require ports 80 or 443 to be open for inbound traffic. Only the bastion receives a public IP. Its security group permits inbound SSH from a configurable trusted CIDR. The application VM has only a private IP, accepts SSH only through the bastion, and uses a managed SNAT gateway for DNS, package installation, Telegram, Object Storage, and the LLM intermediary.

The bastion, its administrative subnet, the shared VPC, and a separate versioned state-backup bucket form a persistent bootstrap layer. They are created manually once and are not included in the FoodBot Terraform state or `terraform destroy`. Terraform runs on the bastion, keeps its active state on the protected bastion disk, and backs state up to the bootstrap bucket after every successful plan-changing command. The FoodBot stack consumes the existing VPC ID and bastion private address as inputs.

Managed PostgreSQL is not exposed to the public internet. The VM and database are created in the same Cloud.ru project, availability zone, VPC, and private subnet. Application access uses an async PostgreSQL connection string.

The Object Storage bucket is private. Recipe source images and PDFs use the standard storage class because they are read immediately after upload and may be accessed during demonstrations. Bucket credentials are provided to the application at runtime and are never committed or passed as sensitive Terraform variables.

## Application data flow

For every Telegram image, document, or media group:

1. validate the extension and Telegram-reported size;
2. download the file to a unique temporary local path;
3. run Tesseract/Poppler OCR on the local path;
4. if `USE_LLM_PARSER=true`, send the OCR text to the configured OpenAI-compatible intermediary;
5. validate the structured response with the existing Pydantic schema;
6. on an LLM timeout, API failure, or invalid response, fall back to the local parser and preserve a user-visible warning;
7. upload the original file to S3 when the S3 backend is enabled;
8. store an `s3://<bucket>/<key>` URI in PostgreSQL; local development stores a filesystem path;
9. remove temporary files in a `finally` path after OCR and upload complete.

S3 object keys use a collision-resistant layout such as `recipes/YYYY/MM/<uuid>.<ext>`. Uploaded objects remain private. The database contains only object references, parsed recipe data, and OCR text.

The first version does not delete S3 objects when recipes are deleted. This avoids coupling database transactions to non-transactional object deletion. The limitation is documented, and lifecycle/manual cleanup is sufficient for a demonstration environment.

## Storage design

The application exposes one storage interface with two implementations:

- `LocalFileStorage` retains the existing local developer behavior;
- `S3FileStorage` uploads completed source files to Cloud.ru Object Storage.

Both implementations accept a Telegram message and return:

- one temporary `Path` suitable for OCR;
- one persistent source reference suitable for storing in the recipe row;
- a cleanup operation for the temporary path.

Backend selection is controlled by `FILE_STORAGE_BACKEND=local|s3`. S3 settings include endpoint, region, bucket, access key ID, secret access key, and optional object prefix. Cloud.ru defaults are `https://s3.cloud.ru` and `ru-central-1`.

## Database design

SQLite remains supported for local development and tests. Cloud deployment uses `postgresql+asyncpg://...` and adds `asyncpg` to runtime dependencies.

The container startup sequence runs `alembic upgrade head` before starting the bot. Existing `Base.metadata.create_all()` behavior is retained only as a development-compatible safety net unless implementation shows it conflicts with migration ownership; the deployment documentation treats Alembic as authoritative.

No schema change is required for S3: `recipes.source_file_path` already accepts text and can store one or more newline-separated S3 URIs for media groups.

## Hybrid OCR and LLM parsing

The intermediary API must expose an OpenAI-compatible endpoint. Configuration uses:

- `USE_LLM_PARSER`;
- `OPENAI_BASE_URL`;
- `OPENAI_API_KEY`;
- `OPENAI_MODEL`;
- a bounded request timeout added for deployment safety.

Local OCR remains mandatory in this version. The LLM receives OCR text, not source images. This keeps the integration independent of provider-specific multimodal request formats and guarantees that the local parser can continue when the intermediary is unavailable.

The bot must never fail an upload solely because the LLM is unavailable. It records a concise warning in the draft and continues with the local parser.

## Manual deployment path

The manual guide creates resources in dependency order:

1. project and availability-zone prerequisites;
2. persistent VPC, administrative subnet, bastion VM, and state-backup bucket;
3. private application subnet, SNAT gateway, and application security group;
4. a private FoodBot VM reached through SSH ProxyJump;
5. Telegram API preflight from the application VM;
6. Managed PostgreSQL in the same private application subnet;
7. private Object Storage bucket and restricted access key;
8. Docker and application checkout;
9. runtime `.env` assembled on the application VM through the bastion;
10. PostgreSQL, S3, and intermediary API preflight checks;
11. migrations, container startup, and end-to-end Telegram smoke test;
12. ordered teardown of the FoodBot layer while preserving the bootstrap layer.

The Telegram preflight runs before creating Managed PostgreSQL so the user can stop early if the primary external dependency is unavailable.

## Terraform deployment path

Terraform creates the same infrastructure:

- application subnet in an existing bootstrap VPC;
- managed SNAT gateway for private application egress;
- security group and rules;
- VM disk, private network interface, and VM without a public IP;
- Managed PostgreSQL cluster with automatic backups;
- S3 bucket through the native `cloudru_evolution_obs_bucket` resource;
- cloud-init that creates a non-root deploy user, installs Docker, and prepares `/opt/foodbot` without embedding secrets.

Account-specific values are explicit input variables: project ID, zone ID/name, bootstrap VPC ID, bastion private IP, VM image ID, VM flavor/specification, PostgreSQL specification ID, SSH public key, repository URL, and deployment branch.

Cloud.ru API credentials and S3 credentials are supplied via provider environment variables. Telegram and LLM secrets are copied to a root-readable `.env` file after `terraform apply`; they do not enter Terraform configuration, plan output, cloud-init, or state.

Terraform outputs include the private VM IP, SSH ProxyJump command, private subnet ID, PostgreSQL connection coordinates that are safe to display, S3 bucket name, and exact next-step commands. Passwords and secret keys are never outputs.

The guide runs `terraform fmt`, `init`, `validate`, `plan`, `apply`, state backup, and `destroy` on the bastion. Teardown is followed by an inventory check for disks, SNAT/public IP resources, database backups, and bucket contents that may prevent or outlive deletion. It explicitly preserves the bastion, bootstrap VPC/admin subnet, and state-backup bucket.

## Telegram API availability risk

Cloud.ru Evolution permits outbound internet access when the private application VM uses SNAT and its security group allows egress. This does not guarantee reachability of Telegram from Russian infrastructure. Regulatory or network-level restrictions may make `api.telegram.org` slow, intermittently reachable, or unavailable, especially for media transfers.

Both deployment paths therefore include an explicit gate from the actual VM:

1. resolve `api.telegram.org`;
2. call `getMe` with a bounded connect/read timeout;
3. perform a small file download through the Bot API;
4. record the timestamp and result in the deployment checklist.

Failure at this gate blocks creation of the remaining paid resources for the manual path and blocks application rollout after the minimal Terraform network/VM stage. Terraform does not implement a proxy, VPN, alternate DNS, hard-coded Telegram IPs, or other bypass mechanism. If the risk materializes, connectivity alternatives will be designed and reviewed as a separate change with legal, security, cost, and operational constraints.

## Error handling and observability

Startup diagnostics distinguish configuration, PostgreSQL, S3, Telegram, and LLM failures without printing secrets. Docker health checking verifies the running bot process and its startup marker; it must not launch a second polling client with the same token.

Runtime behavior includes:

- bounded LLM timeouts and local parser fallback;
- bounded S3 operations with actionable errors;
- guaranteed cleanup of temporary OCR files;
- container restart through Docker Compose;
- logs available with `docker compose logs` and `journalctl` for cloud-init/bootstrap failures.

## Testing strategy

Implementation follows test-driven development for application behavior:

- configuration validates local and S3 modes;
- local storage preserves existing behavior;
- S3 storage uploads bytes with the configured endpoint/bucket/key and returns an S3 URI;
- temporary files are removed after success and after parser/upload failures;
- LLM parsing succeeds through a custom base URL;
- timeout, API error, and invalid structured output fall back to the local parser;
- PostgreSQL URL configuration loads without breaking SQLite tests.

Infrastructure verification includes:

- `terraform fmt -check`;
- `terraform init -backend=false` where provider installation is available;
- `terraform validate`;
- static checks that secrets are absent from tracked files and Terraform outputs;
- Docker Compose config validation;
- the existing Python test suite plus new storage/configuration/parser tests.

Cloud resource creation cannot be executed in CI without the user's Cloud.ru account and credentials. The guides clearly separate locally verifiable configuration from account-level acceptance tests.

## Demonstration checklist

For an interview demonstration, the user should be able to show:

1. the architecture and security boundaries;
2. the manually created VM, private PostgreSQL, and private bucket;
3. successful Telegram/API preflight evidence;
4. a photo or PDF upload that produces OCR text and a structured draft;
5. an object in S3 and a corresponding recipe row in PostgreSQL;
6. fallback behavior when the LLM intermediary is disabled;
7. complete manual teardown;
8. a reviewed Terraform plan and recreated environment;
9. successful `terraform destroy` and the billable-resource cleanup checklist.

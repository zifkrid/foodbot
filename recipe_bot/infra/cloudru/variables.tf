variable "project_id" {
  description = "Cloud.ru Evolution project ID."
  type        = string
}

variable "cloudru_auth_key_id" {
  description = "Service-account personal access key ID. Set with TF_VAR_cloudru_auth_key_id."
  type        = string
  sensitive   = true
}

variable "cloudru_auth_secret" {
  description = "Service-account personal access key secret. Set with TF_VAR_cloudru_auth_secret."
  type        = string
  sensitive   = true
}

variable "object_storage_tenant_id" {
  description = "Object Storage tenant ID shown in the Cloud.ru console."
  type        = string
}

variable "bootstrap_vpc_id" {
  description = "ID of the persistent VPC created together with the bastion."
  type        = string
}

variable "zone_name" {
  description = "Availability-zone name shared by the app VM and PostgreSQL."
  type        = string
  default     = "ru.AZ-1"
}

variable "name_prefix" {
  description = "Prefix for FoodBot resources."
  type        = string
  default     = "foodbot-demo"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,30}$", var.name_prefix))
    error_message = "name_prefix must use lowercase letters, digits, and hyphens."
  }
}

variable "app_subnet_cidr" {
  description = "CIDR for the private application and database subnet."
  type        = string
  default     = "10.20.0.0/24"
}

variable "app_subnet_prefix_length" {
  description = "Prefix length matching app_subnet_cidr."
  type        = number
  default     = 24
}

variable "bastion_private_ip" {
  description = "Private IPv4 address of the persistent bastion, without CIDR suffix."
  type        = string
}

variable "bastion_public_host" {
  description = "Public IP address or DNS name used as the SSH ProxyJump host."
  type        = string
}

variable "ssh_public_key" {
  description = "Public SSH key installed for the deploy user."
  type        = string
}

variable "app_image_id" {
  description = "Cloud.ru image ID for an Ubuntu cloud image."
  type        = string
}

variable "app_flavor_name" {
  description = "Cloud.ru compute flavor name for the application VM."
  type        = string
  default     = "gen-1-2"
}

variable "app_disk_type_name" {
  description = "Cloud.ru boot disk type name."
  type        = string
  default     = "SSD"
}

variable "app_disk_size_gb" {
  description = "Application VM boot disk size in GiB."
  type        = number
  default     = 20
}

variable "repository_url" {
  description = "Public HTTPS Git repository cloned by cloud-init; leave empty for a private repository."
  type        = string
  default     = ""

  validation {
    condition     = var.repository_url == "" || can(regex("^https://", var.repository_url))
    error_message = "repository_url must be empty or use HTTPS."
  }
}

variable "repository_ref" {
  description = "Git branch or tag cloned by cloud-init."
  type        = string
  default     = "codex/cloudru-deployment"
}

variable "postgresql_version" {
  description = "Managed PostgreSQL major version."
  type        = string
  default     = "17"
}

variable "postgresql_specification_id" {
  description = "ID of an available Managed PostgreSQL specification in the selected zone."
  type        = string
}

variable "postgresql_data_gb" {
  description = "Managed PostgreSQL data disk size in GiB."
  type        = number
  default     = 10
}

variable "postgresql_backup_schedule" {
  description = "Cloud.ru Managed PostgreSQL backup schedule."
  type        = string
  default     = "0 3 * * 0"
}

variable "s3_bucket_name" {
  description = "Globally unique private bucket name for source files."
  type        = string
}

variable "s3_bucket_quota_gb" {
  description = "Object Storage bucket quota in GiB."
  type        = number
  default     = 10
}

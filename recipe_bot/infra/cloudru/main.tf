provider "cloudru" {
  project_id               = var.project_id
  auth_key_id              = var.cloudru_auth_key_id
  auth_secret              = var.cloudru_auth_secret
  region                   = "ru-central-1"
  object_storage_tenant_id = var.object_storage_tenant_id

  endpoints = {
    iam_endpoint            = "iam.api.cloud.ru:443"
    compute_endpoint        = "compute.api.cloud.ru:443"
    postgresql_endpoint     = "postgresql.api.cloud.ru:443"
    object_storage_endpoint = "https://s3.cloud.ru"
  }
}

locals {
  cloud_init = templatefile("${path.module}/cloud-init.yaml.tftpl", {
    vm_name        = "${var.name_prefix}-app"
    ssh_public_key = trimspace(var.ssh_public_key)
    repository_url = var.repository_url
    repository_ref = var.repository_ref
  })
}

resource "cloudru_evolution_compute_subnet" "app" {
  project_id = var.project_id
  name       = "${var.name_prefix}-app-subnet"

  zone_identifier = {
    name = var.zone_name
  }

  description    = "Private subnet for FoodBot and Managed PostgreSQL"
  subnet_address = var.app_subnet_cidr
  prefix_length  = var.app_subnet_prefix_length
  routed_network = true
  default        = false
  vpc_id         = var.bootstrap_vpc_id
}

resource "cloudru_evolution_compute_nat_gateway" "app" {
  project_id = var.project_id
  name       = "${var.name_prefix}-snat"

  zone_identifier = {
    name = var.zone_name
  }

  description = "Outbound-only internet access for FoodBot"
  vpc_id      = var.bootstrap_vpc_id
}

resource "cloudru_evolution_compute_security_group" "app" {
  project_id = var.project_id
  name       = "${var.name_prefix}-app-sg"

  zone_identifier = {
    name = var.zone_name
  }

  description = "Private FoodBot VM: SSH from bastion and outbound integrations"
}

resource "cloudru_evolution_compute_security_group_rule" "ssh_from_bastion" {
  security_group_id = cloudru_evolution_compute_security_group.app.id
  direction         = "TRAFFIC_DIRECTION_INGRESS"
  ether_type        = "ETHER_TYPE_IPV4"
  ip_protocol       = "IP_PROTOCOL_TCP"
  port_range        = "22:22"
  remote_ip_prefix  = "${var.bastion_private_ip}/32"
  description       = "SSH only through the persistent bastion"
}

resource "cloudru_evolution_compute_security_group_rule" "egress_tcp" {
  security_group_id = cloudru_evolution_compute_security_group.app.id
  direction         = "TRAFFIC_DIRECTION_EGRESS"
  ether_type        = "ETHER_TYPE_IPV4"
  ip_protocol       = "IP_PROTOCOL_TCP"
  port_range        = "1:65535"
  remote_ip_prefix  = "0.0.0.0/0"
  description       = "HTTPS integrations and private PostgreSQL"
}

resource "cloudru_evolution_compute_security_group_rule" "egress_dns" {
  security_group_id = cloudru_evolution_compute_security_group.app.id
  direction         = "TRAFFIC_DIRECTION_EGRESS"
  ether_type        = "ETHER_TYPE_IPV4"
  ip_protocol       = "IP_PROTOCOL_UDP"
  port_range        = "53:53"
  remote_ip_prefix  = "0.0.0.0/0"
  description       = "DNS resolution"
}

resource "cloudru_evolution_compute_security_group_rule" "egress_ntp" {
  security_group_id = cloudru_evolution_compute_security_group.app.id
  direction         = "TRAFFIC_DIRECTION_EGRESS"
  ether_type        = "ETHER_TYPE_IPV4"
  ip_protocol       = "IP_PROTOCOL_UDP"
  port_range        = "123:123"
  remote_ip_prefix  = "0.0.0.0/0"
  description       = "Clock synchronization"
}

resource "cloudru_evolution_compute_disk" "app" {
  project_id = var.project_id
  name       = "${var.name_prefix}-app-boot"
  size       = var.app_disk_size_gb

  zone_identifier = {
    name = var.zone_name
  }

  disk_type_identifier = {
    name = var.app_disk_type_name
  }

  description = "Encrypted boot disk for FoodBot"
  image_id    = var.app_image_id
  bootable    = true
  encrypted   = true
  readonly    = false
  shared      = false
}

resource "cloudru_evolution_compute_interface" "app" {
  project_id = var.project_id
  name       = "${var.name_prefix}-app-nic"

  zone_identifier = {
    name = var.zone_name
  }

  description                = "Private-only interface for FoodBot"
  subnet_id                  = cloudru_evolution_compute_subnet.app.id
  interface_security_enabled = true
  type                       = "INTERFACE_TYPE_REGULAR"

  security_groups_identifiers = {
    value = [{ id = cloudru_evolution_compute_security_group.app.id }]
  }
}

resource "cloudru_evolution_compute_vm" "app" {
  project_id = var.project_id
  name       = "${var.name_prefix}-app"

  zone_identifier = {
    name = var.zone_name
  }

  flavor_identifier = {
    name = var.app_flavor_name
  }

  description = "Private FoodBot application VM"
  disk_identifiers = [{
    disk_id = cloudru_evolution_compute_disk.app.id
  }]
  network_interfaces = [{
    interface_id = cloudru_evolution_compute_interface.app.id
  }]
  cloud_init_userdata = base64encode(local.cloud_init)

  image_metadata = {
    public_key = {
      string_value = trimspace(var.ssh_public_key)
    }
  }

  depends_on = [cloudru_evolution_compute_nat_gateway.app]
}

resource "cloudru_evolution_postgresql_cluster" "app" {
  project_id       = var.project_id
  name             = "${var.name_prefix}-postgresql"
  description      = "Single-node Managed PostgreSQL for the FoodBot demo"
  subnet_id        = cloudru_evolution_compute_subnet.app.id
  version          = var.postgresql_version
  specification_id = var.postgresql_specification_id
  initial_database = "foodbot"

  storage = {
    pg_data_gb = var.postgresql_data_gb
  }

  backup = {
    schedule              = var.postgresql_backup_schedule
    retention_policy_days = 14
  }

  pooler_config = {
    enabled   = true
    pool_mode = "TRANSACTION"
  }

  primary_standby_mode = false
}

resource "cloudru_evolution_obs_bucket" "app" {
  bucket        = var.s3_bucket_name
  versioning    = true
  storage_class = "STANDARD"
  quota         = var.s3_bucket_quota_gb
  quota_unit    = "GB"
  quota_type    = "BUCKET_SIZE"

  lifecycle_rules = [{
    name    = "abort-incomplete-uploads"
    enabled = true
    abort_incomplete_multipart_upload = {
      days = 7
    }
  }]

  tags = [
    { key = "project", value = "foodbot" },
    { key = "environment", value = "demo" },
    { key = "managed-by", value = "terraform" },
  ]
}

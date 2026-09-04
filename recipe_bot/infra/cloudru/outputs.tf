output "app_vm_private_ip" {
  description = "Private IP address of the FoodBot VM."
  value       = cloudru_evolution_compute_interface.app.ip_address
}

output "ssh_proxyjump_command" {
  description = "SSH command to reach the private VM through the persistent bastion."
  value       = "ssh -J deploy@${var.bastion_public_host} deploy@${cloudru_evolution_compute_interface.app.ip_address}"
}

output "app_subnet_id" {
  description = "Private subnet shared by the app and Managed PostgreSQL."
  value       = cloudru_evolution_compute_subnet.app.id
}

output "postgresql_cluster_id" {
  description = "Managed PostgreSQL cluster ID used for post-apply credential setup."
  value       = cloudru_evolution_postgresql_cluster.app.id
}

output "postgresql_connection_string" {
  description = "Provider-reported PostgreSQL endpoint; add the restricted app credentials after apply."
  value       = cloudru_evolution_postgresql_cluster.app.connection_string
  sensitive   = true
}

output "s3_bucket_name" {
  description = "Private Object Storage bucket for recipe source files."
  value       = cloudru_evolution_obs_bucket.app.bucket
}

output "snat_public_ip" {
  description = "SNAT egress IP useful for diagnosing external API access."
  value       = cloudru_evolution_compute_nat_gateway.app.external_ip.ip_address
}

output "preflight_command" {
  description = "Run after copying the application .env to the private VM."
  value       = "ssh -J deploy@${var.bastion_public_host} deploy@${cloudru_evolution_compute_interface.app.ip_address} 'cd /opt/foodbot/app/recipe_bot && set -a && . ./.env && set +a && ./scripts/preflight.sh'"
}

output "terraform_state_backup_command" {
  description = "Run on the bastion after every apply and before destroy."
  value       = "./recipe_bot/scripts/backup-terraform-state.sh recipe_bot/infra/cloudru/terraform.tfstate <BOOTSTRAP_STATE_BUCKET>"
}

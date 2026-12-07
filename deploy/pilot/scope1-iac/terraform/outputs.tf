output "cluster_topology" {
  description = "Summary of lab nodes managed by Terraform"
  value       = merge(var.k8s_nodes, var.devops_nodes)
}

output "generated_inventory" {
  value = local_file.ansible_inventory.filename
}

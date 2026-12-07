output "vm_ips" {
  description = "IP addresses of provisioned VMware vSphere VMs"
  value       = { for k, v in local.all_vms : k => v.ip }
}

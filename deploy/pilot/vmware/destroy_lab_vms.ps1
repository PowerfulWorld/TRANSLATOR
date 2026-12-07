<#
.SYNOPSIS
    Safely stops or removes the VMware Workstation Kubernetes lab VMs.
#>
[CmdletBinding()]
param(
    [string]$VmrunPath = "C:\Program Files\VMware\VMware Workstation\vmrun.exe",
    [string]$LabRoot   = "$env:USERPROFILE\Documents\Virtual Machines\k8s-mlops-lab",
    [switch]$DeleteVms
)

$ErrorActionPreference = "Stop"
$names = @("mgmt-01", "k8s-cp-01", "k8s-infra-01", "k8s-worker-01", "devops-01")
$running = & $VmrunPath list

foreach ($name in $names) {
    $vmx = Join-Path (Join-Path $LabRoot $name) "$name.vmx"
    if (-not (Test-Path $vmx)) { continue }

    if ($running -contains $vmx) {
        Write-Host "[stop] Shutting down $name..." -ForegroundColor Yellow
        & $VmrunPath -T ws stop $vmx soft
    }

    if ($DeleteVms) {
        Write-Host "[delete] Removing $name..." -ForegroundColor Red
        & $VmrunPath -T ws deleteVM $vmx
    }
}

<#
.SYNOPSIS
    Creates and boots a 5-VM Kubernetes + DevOps/MLOps lab in VMware Workstation
    by cloning a prepared Ubuntu 26.04.1 LTS base VM (linked clones save disk & time).
.DESCRIPTION
    Does NOT touch the host GPU or running services on port 80.
    Prerequisites:
      1. Create ONE base VM named "ubuntu-26.04-base" in VMware Workstation (with open-vm-tools,
         SSH server, user "opsadmin", passwordless sudo, snapshot "base-clean").
      2. Adjust $BaseVmx and $LabRoot below if your Virtual Machines folder differs.
#>
[CmdletBinding()]
param(
    [string]$VmrunPath = "C:\Program Files\VMware\VMware Workstation\vmrun.exe",
    [string]$BaseVmx   = "$env:USERPROFILE\Documents\Virtual Machines\ubuntu-26.04-base\ubuntu-26.04-base.vmx",
    [string]$LabRoot   = "$env:USERPROFILE\Documents\Virtual Machines\k8s-mlops-lab",
    [switch]$StartVms
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path $VmrunPath)) {
    throw "vmrun.exe not found at $VmrunPath"
}
if (-not (Test-Path $BaseVmx)) {
    throw "Base VM .vmx not found at $BaseVmx. Install Ubuntu 24.04 Server into a template VM first (see exercises/PRACTICE_RUNBOOK.md)."
}

$nodes = @(
    @{ Name = "mgmt-01";       Cpus = 2; MemMB = 2048;  Ip = "192.168.92.10" },
    @{ Name = "k8s-cp-01";     Cpus = 4; MemMB = 6144;  Ip = "192.168.92.21" },
    @{ Name = "k8s-infra-01";  Cpus = 6; MemMB = 14336; Ip = "192.168.92.31" },
    @{ Name = "k8s-worker-01"; Cpus = 8; MemMB = 14336; Ip = "192.168.92.50" },
    @{ Name = "devops-01";     Cpus = 4; MemMB = 12288; Ip = "192.168.92.60" }
)

New-Item -ItemType Directory -Path $LabRoot -Force | Out-Null

# Ensure base VM is powered off before creating linked clones
Write-Host "Checking base VM state..." -ForegroundColor Cyan
$running = & $VmrunPath list
if ($running -contains $BaseVmx) {
    Write-Warning "Base VM is currently running. Power it off before cloning."
    exit 1
}

foreach ($n in $nodes) {
    $vmDir = Join-Path $LabRoot $n.Name
    $vmx   = Join-Path $vmDir "$($n.Name).vmx"

    if (Test-Path $vmx) {
        Write-Host "[skip] $($n.Name) already exists at $vmx" -ForegroundColor Yellow
    } else {
        Write-Host "[clone] Creating linked clone $($n.Name) (vCPU=$($n.Cpus), RAM=$($n.MemMB)MB)..." -ForegroundColor Green
        New-Item -ItemType Directory -Path $vmDir -Force | Out-Null
        & $VmrunPath -T ws clone $BaseVmx $vmx linked -snapshot="base-clean" -cloneName="$($n.Name)"
        if ($LASTEXITCODE -ne 0) {
            throw "Failed to clone $($n.Name). Ensure snapshot 'base-clean' exists on base VM."
        }

        # Tune CPU, RAM, and disable nested virtualization (WSL2/WHP compatibility)
        $content = Get-Content $vmx
        $content = $content | Where-Object {
            $_ -notmatch '^(numvcpus|cpuid\.coresPerSocket|memsize|vhv\.enable|displayName)\s*='
        }
        $content += @(
            "displayName = `"$($n.Name)`""
            "numvcpus = `"$($n.Cpus)`""
            "cpuid.coresPerSocket = `"$($n.Cpus)`""
            "memsize = `"$($n.MemMB)`""
            "vhv.enable = `"FALSE`""
        )
        Set-Content -Path $vmx -Value $content -Encoding ASCII
    }

    if ($StartVms) {
        Write-Host "[start] Powering on $($n.Name) headless..." -ForegroundColor Cyan
        & $VmrunPath -T ws start $vmx nogui
    }
}

Write-Host "`nDone. Next step: set static IPs via netplan, copy scope1-iac to mgmt-01 (192.168.92.10), and run bootstrap-mgmt.sh." -ForegroundColor Green

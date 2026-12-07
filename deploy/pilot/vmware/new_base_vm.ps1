<#
.SYNOPSIS
    Создаёт базовую ВМ "ubuntu-26.04-base" в VMware Workstation из скачанного ISO
    (создаёт виртуальный диск .vmdk, файл .vmx, подключает ISO и при -StartGui открывает в VMware).
.EXAMPLE
    .\new_base_vm.ps1 -StartGui
#>
[CmdletBinding()]
param(
    [string]$VmwareDir = "C:\Program Files\VMware\VMware Workstation",
    [string]$IsoPath   = "$env:USERPROFILE\Downloads\ubuntu-26.04.1-live-server-amd64.iso",
    [string]$VmRoot    = "$env:USERPROFILE\Documents\Virtual Machines\ubuntu-26.04-base",
    [string]$VmName    = "ubuntu-26.04-base",
    [int]$Cpus         = 2,
    [int]$MemMB        = 4096,
    [string]$DiskSize  = "60GB",
    [switch]$StartGui
)

$ErrorActionPreference = "Stop"

$vdiskMgr  = Join-Path $VmwareDir "vmware-vdiskmanager.exe"
$vmrun     = Join-Path $VmwareDir "vmrun.exe"
$vmwareGui = Join-Path $VmwareDir "vmware.exe"

if (-not (Test-Path $vdiskMgr)) { throw "Not found: $vdiskMgr" }
if (-not (Test-Path $IsoPath))  { throw "ISO not found: $IsoPath" }

$vmxPath  = Join-Path $VmRoot "$VmName.vmx"
$vmdkPath = Join-Path $VmRoot "$VmName.vmdk"

if (Test-Path $vmxPath) {
    throw "VM already exists at $vmxPath. Remove it first or choose another -VmName."
}

New-Item -ItemType Directory -Path $VmRoot -Force | Out-Null

Write-Host "[1/3] Creating thin 60GB VMDK disk..." -ForegroundColor Cyan
& $vdiskMgr -c -s $DiskSize -a lsilogic -t 0 $vmdkPath
if ($LASTEXITCODE -ne 0) { throw "vmware-vdiskmanager failed" }

Write-Host "[2/3] Writing VMX configuration ($vmxPath)..." -ForegroundColor Cyan
$vmx = @"
.encoding = "UTF-8"
config.version = "8"
virtualHW.version = "21"
displayName = "$VmName"
guestOS = "ubuntu-64"
firmware = "efi"
numvcpus = "$Cpus"
cpuid.coresPerSocket = "$Cpus"
memsize = "$MemMB"
vhv.enable = "FALSE"
scsi0.present = "TRUE"
scsi0.virtualDev = "lsilogic"
scsi0:0.present = "TRUE"
scsi0:0.fileName = "$VmName.vmdk"
sata0.present = "TRUE"
sata0:1.present = "TRUE"
sata0:1.deviceType = "cdrom-image"
sata0:1.fileName = "$IsoPath"
sata0:1.startConnected = "TRUE"
ethernet0.present = "TRUE"
ethernet0.connectionType = "nat"
ethernet0.virtualDev = "e1000e"
ethernet0.addressType = "generated"
usb.present = "TRUE"
pciBridge0.present = "TRUE"
pciBridge4.present = "TRUE"
pciBridge4.virtualDev = "pcieRootPort"
pciBridge4.functions = "8"
vmci0.present = "TRUE"
tools.syncTime = "FALSE"
"@
Set-Content -Path $vmxPath -Value $vmx -Encoding ASCII

Write-Host "[3/3] Base VM created at $vmxPath" -ForegroundColor Green
if ($StartGui) {
    Write-Host "Starting VM in VMware Workstation GUI..." -ForegroundColor Cyan
    & $vmrun -T ws start $vmxPath gui
}
else {
    Write-Host "Run with -StartGui or open $vmxPath in VMware Workstation to install Ubuntu." -ForegroundColor Yellow
}

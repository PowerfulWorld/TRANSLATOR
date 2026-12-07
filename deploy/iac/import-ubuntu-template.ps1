<#
.SYNOPSIS
    Создаёт шаблон Ubuntu в VMware vSphere (Шаг 0 перед Terraform):
    Вариант А — импорт готового Ubuntu Cloud Image (.ova) как Template (быстро, без ручной установки!).
    Вариант Б — создание пустой ВМ под установку с ISO-образа Ubuntu Server.
.NOTES
    Требуется модуль VMware PowerCLI: Install-Module VMware.PowerCLI -Scope CurrentUser
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)] [string]$VCenter,
    [Parameter(Mandatory)] [string]$Datacenter,
    [Parameter(Mandatory)] [string]$Cluster,
    [Parameter(Mandatory)] [string]$Datastore,
    [Parameter(Mandatory)] [string]$Network,
    [string]$TemplateName = "ubuntu-26.04-cloudimg-template",
    [string]$OvaPath      = "",   # Если указан .ova — импортируется Cloud Image и сразу делается Template
    [string]$IsoDatastorePath = "" # Например: "[DS-NVMe-01] iso/ubuntu-26.04.1-live-server-amd64.iso"
)

$ErrorActionPreference = "Stop"
Set-PowerCLIConfiguration -InvalidCertificateAction Ignore -Confirm:$false | Out-Null
Connect-VIServer -Server $VCenter

$vmHost = Get-Cluster -Name $Cluster | Get-VMHost | Where-Object { $_.ConnectionState -eq "Connected" } | Select-Object -First 1
$ds     = Get-Datastore -Name $Datastore

if ($OvaPath) {
    Write-Host "[1/2] Importing Ubuntu Cloud Image OVA into vSphere..." -ForegroundColor Cyan
    $ovfConfig = Get-OvfConfiguration -Ovf $OvaPath
    $ovfConfig.NetworkMapping.VM_Network.Value = Get-VirtualPortGroup -Name $Network -VMHost $vmHost

    $vm = Import-VApp -Source $OvaPath -OvfConfiguration $ovfConfig -Name $TemplateName -VMHost $vmHost -Datastore $ds -DiskStorageFormat Thin
    Write-Host "[2/2] Converting VM to Template ($TemplateName)..." -ForegroundColor Green
    $vm | Set-VM -ToTemplate -Confirm:$false
}
elseif ($IsoDatastorePath) {
    Write-Host "Creating blank VM ($TemplateName) attached to ISO $IsoDatastorePath..." -ForegroundColor Cyan
    $vm = New-VM -Name $TemplateName -VMHost $vmHost -Datastore $ds -NumCpu 2 -MemoryGB 4 `
        -DiskGB 60 -DiskStorageFormat Thin -NetworkName $Network -GuestId "ubuntu64Guest"
    New-CDDrive -VM $vm -IsoPath $IsoDatastorePath -StartConnected:$true -Confirm:$false | Out-Null
    Write-Host "VM created. Open vSphere Web Console, install Ubuntu Server + open-vm-tools, power off, then run: Set-VM -VM $TemplateName -ToTemplate" -ForegroundColor Yellow
}
else {
    throw "Specify either -OvaPath (recommended) or -IsoDatastorePath."
}

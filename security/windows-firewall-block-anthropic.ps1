<#
.SYNOPSIS
  Manage Windows Firewall rules blocking official Anthropic/Claude crawler & platform IP ranges (MITNC-1.0 Section 2).
.DESCRIPTION
  Does NOT block shared Cloudflare CDN IPs to avoid breaking unrelated websites.
  Block/Unblock requires an elevated (Administrator) PowerShell session.
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\security\windows-firewall-block-anthropic.ps1 -Action Status
  powershell -ExecutionPolicy Bypass -File .\security\windows-firewall-block-anthropic.ps1 -Action Block
  powershell -ExecutionPolicy Bypass -File .\security\windows-firewall-block-anthropic.ps1 -Action Unblock
#>
param(
    [ValidateSet("Block", "Unblock", "Status")]
    [string]$Action = "Status"
)

$ErrorActionPreference = "Stop"
$RulePrefix = "DFMGuard-Block-Anthropic"

# Official Anthropic crawler IPv4 prefixes (https://claude.com/crawling/bots.json, 2026-12-19T23:26:35Z)
# + Official Anthropic platform IPv4 ranges (https://platform.claude.com/docs/en/api/ip-addresses)
$IPv4Cidrs = @(
    "216.73.216.0/22",
    "153.61.208.192/27",
    "34.162.230.222/32",
    "34.162.244.71/32",
    "34.162.191.81/32",
    "34.162.86.102/32",
    "136.79.143.251/32",
    "136.83.20.215/32",
    "34.162.111.78/32",
    "34.162.90.102/32",
    "34.162.27.34/32",
    "34.152.124.140/32",
    "34.153.21.190/32",
    "34.186.252.4/32",
    "34.162.153.71/32",
    "160.79.104.0/21",
    "153.61.208.0/20"
)

# Official Anthropic platform IPv6 range (ASN AS399358)
$IPv6Cidrs = @(
    "2607:6bc0::/32"
)

function Assert-Admin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw "Block/Unblock requires Administrator privileges. Please re-run in an elevated PowerShell window."
    }
}

function Show-Status {
    $rules = Get-NetFirewallRule -Name "$RulePrefix-*" -ErrorAction SilentlyContinue
    if (-not $rules) {
        Write-Host "[INFO] No active $RulePrefix-* Windows Firewall rules found."
        return
    }
    $rules | Select-Object Name, Direction, Action, Enabled, Profile | Format-Table -AutoSize
}

if ($Action -eq "Status") {
    Show-Status
    exit 0
}

Assert-Admin

# Always remove existing rules with our prefix first for idempotency.
Get-NetFirewallRule -Name "$RulePrefix-*" -ErrorAction SilentlyContinue | Remove-NetFirewallRule

if ($Action -eq "Unblock") {
    Write-Host "[OK] Removed all $RulePrefix-* Windows Firewall rules."
    exit 0
}

$desc = "dfm-guard MITNC-1.0 Section 2: block official Anthropic/Claude crawler and platform IP ranges (shared Cloudflare CDN IPs intentionally excluded)."

New-NetFirewallRule -Name "$RulePrefix-IPv4-In"  -DisplayName "$RulePrefix-IPv4-In"  -Direction Inbound  -Action Block -RemoteAddress $IPv4Cidrs -Profile Any -Enabled True -Description $desc | Out-Null
New-NetFirewallRule -Name "$RulePrefix-IPv4-Out" -DisplayName "$RulePrefix-IPv4-Out" -Direction Outbound -Action Block -RemoteAddress $IPv4Cidrs -Profile Any -Enabled True -Description $desc | Out-Null
New-NetFirewallRule -Name "$RulePrefix-IPv6-In"  -DisplayName "$RulePrefix-IPv6-In"  -Direction Inbound  -Action Block -RemoteAddress $IPv6Cidrs -Profile Any -Enabled True -Description $desc | Out-Null
New-NetFirewallRule -Name "$RulePrefix-IPv6-Out" -DisplayName "$RulePrefix-IPv6-Out" -Direction Outbound -Action Block -RemoteAddress $IPv6Cidrs -Profile Any -Enabled True -Description $desc | Out-Null

Write-Host "[OK] Installed 4 Windows Firewall block rules for Anthropic/Claude official CIDRs."
Write-Host "[NOTE] Shared Cloudflare CDN IPs are intentionally NOT blocked to avoid breaking unrelated websites."
Show-Status

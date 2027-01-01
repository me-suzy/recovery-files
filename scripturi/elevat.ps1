# Rulează un script Python ca administrator și arată ce a scris. Exemplu: .\elevat.ps1 scripturi\proba_g.py
param([Parameter(Mandatory)][string]$Script, [string]$Arg = "")
$root = Split-Path $PSScriptRoot
$log = Join-Path $env:TEMP "recovery_elevat.log"
Remove-Item -LiteralPath $log -ErrorAction SilentlyContinue
$cmd = "/c cd /d `"$root`" && set PYTHONIOENCODING=utf-8&& set PYTHONPATH=.&& python `"$Script`" $Arg > `"$log`" 2>&1"
$p = Start-Process cmd.exe -ArgumentList $cmd -Verb RunAs -WindowStyle Hidden -PassThru -Wait
Get-Content -LiteralPath $log -Encoding UTF8
exit $p.ExitCode

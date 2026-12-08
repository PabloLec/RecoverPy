# Run `python bench.py ordinary-user <disk> --report <file>` as the disposable
# standard account the workflow created. Its name and password come from the
# environment, never from a command line.
param(
    [Parameter(Mandatory)][string]$Python,
    [Parameter(Mandatory)][string]$Bench,
    [Parameter(Mandatory)][string]$Disk,
    [Parameter(Mandatory)][string]$Report
)
$ErrorActionPreference = 'Stop'

$password = ConvertTo-SecureString $env:RECOVERPY_STANDARD_PASSWORD -AsPlainText -Force
$account = New-Object System.Management.Automation.PSCredential(".\$env:RECOVERPY_STANDARD_USER", $password)
$child = Start-Process -FilePath $Python `
    -ArgumentList @($Bench, 'ordinary-user', $Disk, '--report', $Report) `
    -Credential $account -LoadUserProfile -NoNewWindow -Wait -PassThru `
    -WorkingDirectory $env:PUBLIC
exit $child.ExitCode

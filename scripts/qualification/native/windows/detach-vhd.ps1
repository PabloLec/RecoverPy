# Detach the fixture VHD, designated by its image path only.
param([Parameter(Mandatory)][string]$Image)
$ErrorActionPreference = 'Stop'

$images = @(Get-DiskImage -ImagePath $Image)
if ($images.Count -ne 1) { throw 'ambiguous disk image' }
if ($images[0].Attached) { Dismount-DiskImage -ImagePath $Image | Out-Null }

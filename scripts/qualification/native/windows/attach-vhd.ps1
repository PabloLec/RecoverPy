# Attach the fixture VHD read-only without a drive letter, then describe the
# disk it became, as JSON, for the attestation of bench.py.
param([Parameter(Mandatory)][string]$Image)
$ErrorActionPreference = 'Stop'

Mount-DiskImage -ImagePath $Image -Access ReadOnly -NoDriveLetter | Out-Null

$images = @(Get-DiskImage -ImagePath $Image)
if ($images.Count -ne 1) { throw 'ambiguous disk image' }
$disks = @($images[0] | Get-Disk)
if ($disks.Count -ne 1) { throw 'ambiguous disk' }
$disk = $disks[0]

[ordered]@{
    image_path      = $images[0].ImagePath
    attached        = $images[0].Attached
    is_boot         = $disk.IsBoot
    is_system       = $disk.IsSystem
    is_read_only    = $disk.IsReadOnly
    size            = $disk.Size
    disk_number     = $disk.Number
    partition_style = [string]$disk.PartitionStyle
} | ConvertTo-Json -Compress

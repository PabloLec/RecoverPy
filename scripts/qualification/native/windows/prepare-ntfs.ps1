# Attach the fresh fixture VHD writable, format its first partition NTFS and
# mount it on the bench's private empty folder; describe the result as JSON.
# Only the disk of this exact image path is touched; nothing else is formatted.
param(
    [Parameter(Mandatory)][string]$Image,
    [Parameter(Mandatory)][string]$AccessPath
)
$ErrorActionPreference = 'Stop'

Mount-DiskImage -ImagePath $Image -Access ReadWrite -NoDriveLetter | Out-Null

$images = @(Get-DiskImage -ImagePath $Image)
if ($images.Count -ne 1) { throw 'ambiguous disk image' }
$disks = @($images[0] | Get-Disk)
if ($disks.Count -ne 1) { throw 'ambiguous disk' }
$disk = $disks[0]
if ($disk.IsBoot -or $disk.IsSystem) { throw 'refusing a boot or system disk' }

$partitions = @(Get-Partition -DiskNumber $disk.Number | Where-Object PartitionNumber -eq 1)
if ($partitions.Count -ne 1) { throw 'fixture partition not found' }
$partition = $partitions[0]
if ($partition.Offset -ne 1048576) { throw 'unexpected fixture partition offset' }

$volume = $partition | Format-Volume -FileSystem NTFS -NewFileSystemLabel RPYFS -Confirm:$false
$folder = (Resolve-Path -LiteralPath $AccessPath).Path.TrimEnd('\') + '\'
if (@(Get-ChildItem -LiteralPath $folder -Force).Count -ne 0) { throw 'mount folder not empty' }
$partition | Add-PartitionAccessPath -AccessPath $folder
$mounted = @((Get-Partition -DiskNumber $disk.Number -PartitionNumber 1).AccessPaths) -contains $folder
if (-not $mounted) { throw 'access path not attached to the fixture partition' }

[ordered]@{
    image_path      = $images[0].ImagePath
    attached        = $images[0].Attached
    is_boot         = $disk.IsBoot
    is_system       = $disk.IsSystem
    is_read_only    = $disk.IsReadOnly
    size            = $disk.Size
    disk_number     = $disk.Number
    partition_style = [string]$disk.PartitionStyle
    file_system     = [string]$volume.FileSystem
} | ConvertTo-Json -Compress

# Unmount the fixture partition from the bench's folder, then detach the VHD
# (designated by its image path only); Windows flushes the volume on dismount.
param(
    [Parameter(Mandatory)][string]$Image,
    [Parameter(Mandatory)][string]$AccessPath
)
$ErrorActionPreference = 'Stop'

$images = @(Get-DiskImage -ImagePath $Image)
if ($images.Count -ne 1) { throw 'ambiguous disk image' }
if ($images[0].Attached) {
    $disk = @($images[0] | Get-Disk)[0]
    $folder = (Resolve-Path -LiteralPath $AccessPath).Path.TrimEnd('\') + '\'
    $partition = Get-Partition -DiskNumber $disk.Number -PartitionNumber 1
    if (@($partition.AccessPaths) -contains $folder) {
        $partition | Remove-PartitionAccessPath -AccessPath $folder
    }
    Dismount-DiskImage -ImagePath $Image | Out-Null
}

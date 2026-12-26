/* Native SDK layout proof only. No disk access. Compile as C++17 on Windows,
   C11 on POSIX. Fail closed on mismatch.
   The kit values (reference §23.2) are checked against the SDK, then the
   values RecoverPy actually uses (product_abi.h, generated from the Python
   adapters by scripts/qualification/product_abi.py) against the SDK. */
#define _FILE_OFFSET_BITS 64
#include <stddef.h>
#include <stdio.h>
#include "product_abi.h"
#ifdef __cplusplus
#define CHECK(x,y) static_assert((x)==(y), #x)
#else
#define CHECK(x,y) _Static_assert((x)==(y), #x)
#endif
#if defined(_WIN32)
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0A00
#endif
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <winioctl.h>
#include <cfgmgr32.h>
#include <virtdisk.h>
CHECK(sizeof(void*), 8);
CHECK(sizeof(LONG), 4);
CHECK(sizeof(DWORD), 4);
CHECK(sizeof(BOOL), 4);
CHECK(sizeof(BOOLEAN), 1);
CHECK(sizeof(WCHAR), 2);
CHECK(sizeof(GUID), 16);
CHECK(sizeof(LARGE_INTEGER), 8);
CHECK(sizeof(GET_LENGTH_INFORMATION), 8);
CHECK(sizeof(DISK_GEOMETRY), 24);
CHECK(sizeof(DISK_GEOMETRY_EX), 40);
CHECK(sizeof(PARTITION_INFORMATION_GPT), 112);
CHECK(sizeof(PARTITION_INFORMATION_EX), 144);
CHECK(sizeof(DRIVE_LAYOUT_INFORMATION_GPT), 40);
CHECK(sizeof(DRIVE_LAYOUT_INFORMATION_EX), 192);
CHECK(sizeof(DISK_EXTENT), 24);
CHECK(sizeof(VOLUME_DISK_EXTENTS), 32);
CHECK(sizeof(STORAGE_PROPERTY_QUERY), 12);
CHECK(sizeof(STORAGE_DEVICE_DESCRIPTOR), 40);
CHECK(sizeof(STORAGE_ACCESS_ALIGNMENT_DESCRIPTOR), 28);
CHECK(sizeof(STORAGE_DEVICE_NUMBER), 12);
CHECK(sizeof(STORAGE_DEVICE_NUMBER_EX), 40);
CHECK(sizeof(STORAGE_HOTPLUG_INFO), 8);
CHECK(sizeof(FILE_STANDARD_INFO), 24);
CHECK(sizeof(FILE_ATTRIBUTE_TAG_INFO), 8);
CHECK(sizeof(FILE_ID_INFO), 24);
CHECK(sizeof(VIRTUAL_STORAGE_TYPE), 20);
CHECK(sizeof(STORAGE_DEPENDENCY_INFO_TYPE_1), 28);
CHECK(sizeof(STORAGE_DEPENDENCY_INFO_TYPE_2), 64);
CHECK((offsetof(LARGE_INTEGER, QuadPart)), 0);
CHECK((offsetof(GUID, Data1)), 0);
CHECK((offsetof(GUID, Data2)), 4);
CHECK((offsetof(GUID, Data3)), 6);
CHECK((offsetof(GUID, Data4)), 8);
CHECK((offsetof(DISK_GEOMETRY, BytesPerSector)), 20);
CHECK((offsetof(DISK_GEOMETRY_EX, DiskSize)), 24);
CHECK((offsetof(DISK_GEOMETRY_EX, Data)), 32);
CHECK((offsetof(PARTITION_INFORMATION_GPT, PartitionId)), 16);
CHECK((offsetof(PARTITION_INFORMATION_GPT, Attributes)), 32);
CHECK((offsetof(PARTITION_INFORMATION_GPT, Name)), 40);
CHECK((offsetof(PARTITION_INFORMATION_EX, StartingOffset)), 8);
CHECK((offsetof(PARTITION_INFORMATION_EX, PartitionLength)), 16);
CHECK((offsetof(PARTITION_INFORMATION_EX, PartitionNumber)), 24);
CHECK((offsetof(PARTITION_INFORMATION_EX, RewritePartition)), 28);
CHECK((offsetof(PARTITION_INFORMATION_EX, Gpt)), 32);
CHECK((offsetof(PARTITION_INFORMATION_EX, Mbr)), 32);
CHECK((offsetof(DRIVE_LAYOUT_INFORMATION_EX, PartitionCount)), 4);
CHECK((offsetof(DRIVE_LAYOUT_INFORMATION_EX, Gpt)), 8);
CHECK((offsetof(DRIVE_LAYOUT_INFORMATION_EX, PartitionEntry)), 48);
CHECK((offsetof(DRIVE_LAYOUT_INFORMATION_GPT, StartingUsableOffset)), 16);
CHECK((offsetof(DRIVE_LAYOUT_INFORMATION_GPT, UsableLength)), 24);
CHECK((offsetof(DRIVE_LAYOUT_INFORMATION_GPT, MaxPartitionCount)), 32);
CHECK((offsetof(DISK_EXTENT, StartingOffset)), 8);
CHECK((offsetof(DISK_EXTENT, ExtentLength)), 16);
CHECK((offsetof(VOLUME_DISK_EXTENTS, Extents)), 8);
CHECK((offsetof(STORAGE_DEVICE_DESCRIPTOR, RemovableMedia)), 10);
CHECK((offsetof(STORAGE_DEVICE_DESCRIPTOR, VendorIdOffset)), 12);
CHECK((offsetof(STORAGE_DEVICE_DESCRIPTOR, ProductIdOffset)), 16);
CHECK((offsetof(STORAGE_DEVICE_DESCRIPTOR, ProductRevisionOffset)), 20);
CHECK((offsetof(STORAGE_DEVICE_DESCRIPTOR, SerialNumberOffset)), 24);
CHECK((offsetof(STORAGE_DEVICE_DESCRIPTOR, BusType)), 28);
CHECK((offsetof(STORAGE_DEVICE_DESCRIPTOR, RawPropertiesLength)), 32);
CHECK((offsetof(STORAGE_DEVICE_DESCRIPTOR, RawDeviceProperties)), 36);
CHECK((offsetof(STORAGE_ACCESS_ALIGNMENT_DESCRIPTOR, BytesPerLogicalSector)), 16);
CHECK((offsetof(STORAGE_ACCESS_ALIGNMENT_DESCRIPTOR, BytesPerPhysicalSector)), 20);
CHECK((offsetof(STORAGE_ACCESS_ALIGNMENT_DESCRIPTOR, BytesOffsetForSectorAlignment)), 24);
CHECK((offsetof(STORAGE_DEVICE_NUMBER_EX, DeviceType)), 12);
CHECK((offsetof(STORAGE_DEVICE_NUMBER_EX, DeviceNumber)), 16);
CHECK((offsetof(STORAGE_DEVICE_NUMBER_EX, DeviceGuid)), 20);
CHECK((offsetof(STORAGE_DEVICE_NUMBER_EX, PartitionNumber)), 36);
CHECK((offsetof(STORAGE_HOTPLUG_INFO, MediaRemovable)), 4);
CHECK((offsetof(STORAGE_HOTPLUG_INFO, DeviceHotplug)), 6);
CHECK((offsetof(FILE_STANDARD_INFO, EndOfFile)), 8);
CHECK((offsetof(FILE_STANDARD_INFO, NumberOfLinks)), 16);
CHECK((offsetof(FILE_STANDARD_INFO, DeletePending)), 20);
CHECK((offsetof(FILE_STANDARD_INFO, Directory)), 21);
CHECK((offsetof(FILE_ID_INFO, FileId)), 8);
CHECK((offsetof(STORAGE_DEPENDENCY_INFO_TYPE_2, VirtualStorageType)), 8);
CHECK((offsetof(STORAGE_DEPENDENCY_INFO_TYPE_2, AncestorLevel)), 28);
CHECK((offsetof(STORAGE_DEPENDENCY_INFO_TYPE_2, DependencyDeviceName)), 32);
CHECK((offsetof(STORAGE_DEPENDENCY_INFO_TYPE_2, HostVolumeName)), 40);
CHECK((offsetof(STORAGE_DEPENDENCY_INFO_TYPE_2, DependentVolumeName)), 48);
CHECK((offsetof(STORAGE_DEPENDENCY_INFO_TYPE_2, DependentVolumeRelativePath)), 56);
CHECK((offsetof(STORAGE_DEPENDENCY_INFO, Version2Entries)), 8);
CHECK(StorageAccessAlignmentProperty, 6);
CHECK(PropertyStandardQuery, 0);
CHECK(PARTITION_STYLE_MBR, 0);
CHECK(PARTITION_STYLE_GPT, 1);
CHECK(PARTITION_STYLE_RAW, 2);
CHECK(IOCTL_DISK_GET_LENGTH_INFO, 0x0007405c);
CHECK(IOCTL_DISK_GET_DRIVE_LAYOUT_EX, 0x00070050);
CHECK(IOCTL_DISK_GET_DRIVE_GEOMETRY_EX, 0x000700a0);
CHECK(IOCTL_DISK_IS_WRITABLE, 0x00070024);
CHECK(IOCTL_STORAGE_QUERY_PROPERTY, 0x002d1400);
CHECK(IOCTL_STORAGE_GET_DEVICE_NUMBER, 0x002d1080);
CHECK(IOCTL_STORAGE_GET_DEVICE_NUMBER_EX, 0x002d1084);
CHECK(IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS, 0x00560000);
CHECK(IOCTL_STORAGE_CHECK_VERIFY, 0x002d4800);
CHECK(IOCTL_STORAGE_CHECK_VERIFY2, 0x002d0800);
CHECK(IOCTL_STORAGE_GET_HOTPLUG_INFO, 0x002d0c14);
CHECK(FSCTL_ALLOW_EXTENDED_DASD_IO, 0x00090083);
CHECK(FSCTL_SET_SPARSE, 0x000900c4);
CHECK(CR_BUFFER_SMALL, 0x1a);
CHECK(FileStandardInfo, 1);
CHECK(FileAttributeTagInfo, 9);
CHECK(FileIdInfo, 18);
CHECK(IOCTL_DISK_GET_LENGTH_INFO, RP_IOCTL_DISK_GET_LENGTH_INFO);
CHECK(IOCTL_DISK_GET_DRIVE_LAYOUT_EX, RP_IOCTL_DISK_GET_DRIVE_LAYOUT_EX);
CHECK(IOCTL_DISK_GET_DRIVE_GEOMETRY_EX, RP_IOCTL_DISK_GET_DRIVE_GEOMETRY_EX);
CHECK(IOCTL_STORAGE_QUERY_PROPERTY, RP_IOCTL_STORAGE_QUERY_PROPERTY);
CHECK(IOCTL_STORAGE_GET_DEVICE_NUMBER, RP_IOCTL_STORAGE_GET_DEVICE_NUMBER);
CHECK(IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS, RP_IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS);
CHECK(FSCTL_ALLOW_EXTENDED_DASD_IO, RP_FSCTL_ALLOW_EXTENDED_DASD_IO);
CHECK(GENERIC_READ, RP_GENERIC_READ);
CHECK(FILE_READ_ATTRIBUTES, RP_FILE_READ_ATTRIBUTES);
CHECK(FILE_SHARE_READ, RP_FILE_SHARE_READ);
CHECK(FILE_SHARE_WRITE, RP_FILE_SHARE_WRITE);
CHECK(FILE_SHARE_DELETE, RP_FILE_SHARE_DELETE);
CHECK(FILE_FLAG_BACKUP_SEMANTICS, RP_FILE_FLAG_BACKUP_SEMANTICS);
CHECK(VOLUME_NAME_GUID, RP_VOLUME_NAME_GUID);
CHECK(GET_STORAGE_DEPENDENCY_FLAG_HOST_VOLUMES, RP_STORAGE_DEPENDENCY_HOST_VOLUMES);
CHECK(GET_STORAGE_DEPENDENCY_FLAG_DISK_HANDLE, RP_STORAGE_DEPENDENCY_DISK_HANDLE);
CHECK(STORAGE_DEPENDENCY_INFO_VERSION_2, RP_STORAGE_DEPENDENCY_VERSION);
CHECK(sizeof(STORAGE_DEPENDENCY_INFO_TYPE_2), RP_STORAGE_DEPENDENCY_ROW);
CHECK((offsetof(STORAGE_DEPENDENCY_INFO, NumberEntries)), 4);
CHECK((offsetof(STORAGE_DEPENDENCY_INFO, Version2Entries)), 8);
CHECK((offsetof(STORAGE_DEPENDENCY_INFO_TYPE_2, DependencyDeviceName)), 32);
CHECK((offsetof(STORAGE_DEPENDENCY_INFO_TYPE_2, HostVolumeName)), 40);
CHECK(ERROR_MORE_DATA, RP_ERROR_MORE_DATA);
CHECK(CR_BUFFER_SMALL, RP_CR_BUFFER_SMALL);
CHECK(sizeof(STORAGE_PROPERTY_QUERY), RP_STORAGE_PROPERTY_QUERY_SIZE);
#define PROFILE "windows"
#elif defined(__APPLE__)
#include <sys/types.h>
#include <sys/mount.h>
#include <sys/disk.h>
#include <IOKit/IOKitLib.h>
#include <CoreFoundation/CoreFoundation.h>
CHECK(sizeof(void*), 8);
CHECK(sizeof(long), 8);
CHECK(sizeof(off_t), 8);
CHECK(sizeof(CFIndex), 8);
CHECK(sizeof(CFTypeID), 8);
CHECK(sizeof(CFRange), 16);
CHECK(sizeof(Boolean), 1);
CHECK(sizeof(io_object_t), 4);
CHECK(sizeof(io_iterator_t), 4);
CHECK(sizeof(boolean_t), 4);
CHECK(sizeof(struct statfs), 2168);
CHECK((offsetof(CFRange, length)), 8);
CHECK((offsetof(struct statfs, f_bsize)), 0);
CHECK((offsetof(struct statfs, f_iosize)), 4);
CHECK((offsetof(struct statfs, f_blocks)), 8);
CHECK((offsetof(struct statfs, f_bavail)), 24);
CHECK((offsetof(struct statfs, f_fsid)), 48);
CHECK((offsetof(struct statfs, f_owner)), 56);
CHECK((offsetof(struct statfs, f_flags)), 64);
CHECK((offsetof(struct statfs, f_fstypename)), 72);
CHECK((offsetof(struct statfs, f_mntonname)), 88);
CHECK((offsetof(struct statfs, f_mntfromname)), 1112);
CHECK(DKIOCGETBLOCKSIZE, 0x40046418u);
CHECK(DKIOCGETBLOCKCOUNT, 0x40086419u);
CHECK(DKIOCISWRITABLE, 0x4004641du);
CHECK(DKIOCGETPHYSICALBLOCKSIZE, 0x4004644du);
CHECK(MNT_NOWAIT, 2);
CHECK(DKIOCGETBLOCKSIZE, RP_DKIOCGETBLOCKSIZE);
CHECK(DKIOCGETBLOCKCOUNT, RP_DKIOCGETBLOCKCOUNT);
CHECK(DKIOCGETPHYSICALBLOCKSIZE, RP_DKIOCGETPHYSICALBLOCKSIZE);
CHECK(MNT_NOWAIT, RP_MNT_NOWAIT);
CHECK(MNAMELEN, RP_MNAMELEN);
CHECK(MFSTYPENAMELEN, RP_MFSTYPENAMELEN);
CHECK(sizeof(struct statfs), RP_STATFS_SIZE);
CHECK((offsetof(struct statfs, f_fsid)), RP_STATFS_FSID);
CHECK((offsetof(struct statfs, f_flags)), RP_STATFS_FLAGS);
CHECK((offsetof(struct statfs, f_fstypename)), RP_STATFS_FSTYPENAME);
CHECK((offsetof(struct statfs, f_mntonname)), RP_STATFS_MNTONNAME);
CHECK((offsetof(struct statfs, f_mntfromname)), RP_STATFS_MNTFROMNAME);
CHECK(sizeof(CFRange), RP_CFRANGE_SIZE);
CHECK((offsetof(CFRange, length)), RP_CFRANGE_LENGTH);
CHECK(sizeof(CFIndex), RP_CFINDEX_SIZE);
CHECK(sizeof(io_object_t), RP_IO_OBJECT_SIZE);
CHECK(kCFStringEncodingUTF8, RP_CF_UTF8);
CHECK(kCFNumberSInt64Type, RP_CF_SINT64);
#define PROFILE "darwin"
#elif defined(__linux__)
#include <sys/types.h>
#include <sys/ioctl.h>
#include <linux/fs.h>
#include <linux/loop.h>
#include <linux/btrfs.h>
CHECK(sizeof(void*), 8);
CHECK(sizeof(off_t), 8);
CHECK(sizeof(size_t), 8);
CHECK(BLKSSZGET, 0x1268u);
CHECK(BLKROGET, 0x125eu);
CHECK(BLKPBSZGET, 0x127bu);
CHECK(BLKGETSIZE64, 0x80081272u);
CHECK(BLKGETDISKSEQ, 0x80081280u);
CHECK(LOOP_GET_STATUS64, 0x4c05u);
CHECK(sizeof(struct loop_info64), 232);
CHECK((offsetof(struct loop_info64,lo_device)), 0);
CHECK((offsetof(struct loop_info64,lo_inode)), 8);
CHECK((offsetof(struct loop_info64,lo_offset)), 24);
CHECK((offsetof(struct loop_info64,lo_sizelimit)), 32);
CHECK((offsetof(struct loop_info64,lo_flags)), 52);
CHECK(BTRFS_IOC_FS_INFO, 0x8400941fu);
CHECK(sizeof(struct btrfs_ioctl_fs_info_args), 1024);
CHECK((offsetof(struct btrfs_ioctl_fs_info_args,num_devices)), 8);
CHECK((offsetof(struct btrfs_ioctl_fs_info_args,fsid)), 16);
CHECK(BLKGETSIZE64, RP_BLKGETSIZE64);
CHECK(BLKSSZGET, RP_BLKSSZGET);
CHECK(BLKPBSZGET, RP_BLKPBSZGET);
CHECK(BLKGETDISKSEQ, RP_BLKGETDISKSEQ);
CHECK(BTRFS_IOC_FS_INFO, RP_BTRFS_IOC_FS_INFO);
CHECK(sizeof(struct btrfs_ioctl_fs_info_args), RP_BTRFS_FS_INFO_SIZE);
#define PROFILE "linux"
#else
#error unsupported target
#endif
int main(void) {
    printf("{\"profile\":\"%s\",\"pointer_bits\":%zu,\"status\":\"PASS\"}\n", PROFILE, 8*sizeof(void*));
    return 0;
}

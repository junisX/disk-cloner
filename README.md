# Disk Cloner

Disk Cloner is a Windows desktop utility for creating a raw copy of one physical disk onto another.

> [!WARNING]
> Raw disk cloning overwrites every byte on the target disk. It destroys existing data and partitions. Use a disposable target disk and back up all data first.

## Features

- Lists physical disks with size, bus type, and system/boot status
- Blocks source and target selection when a disk is marked as system or boot
- Requires administrator privileges
- Requires both an explicit confirmation and a typed safety phrase
- Copies in 8 MB blocks with progress reporting
- Flashes the target and verifies a SHA-256 digest
- Cancels safely between copy blocks

## Requirements

- Windows 10 or Windows 11
- Administrator privileges
- Python 3.12 or later
- A target disk at least as large as the source disk

## Run

```powershell
python disk_cloner.py
```

Run the terminal and application as Administrator. The application refuses to operate on system and boot disks.

## Safety notes

Before cloning:

1. Disconnect all disks except the source and target.
2. Back up any target data you need.
3. Make sure Windows does not expose removable storage as the system disk.
4. Double-check the source and target disk numbers.
5. Use this only on disks you own and have permission to modify.

The project does not create a boot environment or resize partitions. After a successful raw clone, Windows may require changing boot settings or repairing partition metadata before the target is bootable.
## Download

The latest Windows executable is available on the [Releases page](https://github.com/junisX/disk-cloner/releases/latest).


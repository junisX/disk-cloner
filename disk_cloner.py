import ctypes
import hashlib
import json
import os
import subprocess
import threading
import tkinter as tk
from tkinter import messagebox, ttk

OPEN_EXISTING = 3
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x1
FILE_SHARE_WRITE = 0x2
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
IOCTL_DISK_GET_LENGTH_INFO = 0x7405C


def is_elevated():
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def run_powershell(command):
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", command],
        capture_output=True,
        text=True,
        startupinfo=startupinfo,
        check=True,
    )
    return result.stdout


def list_disks():
    command = (
        "Get-Disk | Select-Object Number,FriendlyName,BusType,Size,IsSystem,IsBoot,PartitionStyle "
        "| ConvertTo-Json -Compress"
    )
    try:
        data = json.loads(run_powershell(command))
    except (subprocess.SubprocessError, json.JSONDecodeError):
        return []
    if isinstance(data, dict):
        data = [data]

    disks = []
    for item in data:
        size = int(item.get("Size") or 0)
        disks.append(
            {
                "number": int(item["Number"]),
                "name": item.get("FriendlyName") or "Unknown disk",
                "bus": item.get("BusType") or "Unknown",
                "size": size,
                "is_system": bool(item.get("IsSystem")),
                "is_boot": bool(item.get("IsBoot")),
                "partition_style": item.get("PartitionStyle"),
            }
        )
    return sorted(disks, key=lambda disk: disk["number"])


def format_size(size):
    units = ["B", "KB", "MB", "GB", "TB"]
    value = float(size)
    for unit in units:
        if value < 1000 or unit == units[-1]:
            return f"{value:.1f} {unit}"
        value /= 1000


def open_disk(number, write=False):
    access = GENERIC_READ | (GENERIC_WRITE if write else 0)
    share = FILE_SHARE_READ | FILE_SHARE_WRITE if not write else 0
    handle = ctypes.windll.kernel32.CreateFileW(
        f"\\\\.\\PhysicalDrive{number}",
        access,
        share,
        None,
        OPEN_EXISTING,
        0,
        None,
    )
    if handle in (INVALID_HANDLE_VALUE, None):
        error = ctypes.windll.kernel32.GetLastError()
        raise OSError(error, f"Cannot open PhysicalDrive{number}")
    return handle


def disk_length(handle):
    length = ctypes.c_ulonglong(0)
    returned = ctypes.c_ulong(0)
    result = ctypes.windll.kernel32.DeviceIoControl(
        handle,
        IOCTL_DISK_GET_LENGTH_INFO,
        None,
        0,
        ctypes.byref(length),
        ctypes.sizeof(length),
        ctypes.byref(returned),
        None,
    )
    if not result:
        error = ctypes.windll.kernel32.GetLastError()
        raise OSError(error, "Cannot determine disk size")
    return length.value


def clone_disk(source_number, target_number, progress_callback, stopped):
    source = open_disk(source_number, write=False)
    target = None
    source_length = disk_length(source)
    target = open_disk(target_number, write=True)
    target_length = disk_length(target)

    if target_length < source_length:
        raise ValueError("Target disk is smaller than source disk")

    chunk_size = 8 * 1024 * 1024
    position = 0

    try:
        while position < source_length:
            if stopped.is_set():
                raise InterruptedError("Cloning cancelled")

            count = min(chunk_size, source_length - position)
            ctypes.windll.kernel32.SetFilePointerEx.argtypes = [
                ctypes.c_void_p,
                ctypes.c_longlong,
                ctypes.POINTER(ctypes.c_longlong),
                ctypes.c_ulong,
            ]
            result_position = ctypes.c_longlong(0)
            if not ctypes.windll.kernel32.SetFilePointerEx(
                source, position, ctypes.byref(result_position), 0
            ):
                raise OSError(ctypes.windll.kernel32.GetLastError(), "Cannot seek source disk")
            if not ctypes.windll.kernel32.SetFilePointerEx(
                target, position, ctypes.byref(result_position), 0
            ):
                raise OSError(ctypes.windll.kernel32.GetLastError(), "Cannot seek target disk")

            buffer = ctypes.create_string_buffer(count)
            bytes_read = ctypes.c_ulong(0)
            if not ctypes.windll.kernel32.ReadFile(
                source, buffer, count, ctypes.byref(bytes_read), None
            ):
                raise OSError(ctypes.windll.kernel32.GetLastError(), "Cannot read source disk")

            actual = bytes(buffer[: bytes_read.value])
            bytes_written = ctypes.c_ulong(0)
            if not ctypes.windll.kernel32.WriteFile(
                target, actual, len(actual), ctypes.byref(bytes_written), None
            ):
                raise OSError(ctypes.windll.kernel32.GetLastError(), "Cannot write target disk")
            if bytes_written.value != len(actual):
                raise OSError("Target disk accepted a partial write")

            position += len(actual)
            progress_callback(position, source_length)

        if not ctypes.windll.kernel32.FlushFileBuffers(target):
            raise OSError(ctypes.windll.kernel32.GetLastError(), "Cannot flush target disk")

        position = 0
        while position < source_length:
            count = min(chunk_size, source_length - position)
            result_position = ctypes.c_longlong(0)
            if not ctypes.windll.kernel32.SetFilePointerEx(
                source, position, ctypes.byref(result_position), 0
            ):
                raise OSError(ctypes.windll.kernel32.GetLastError(), "Cannot seek source disk")
            if not ctypes.windll.kernel32.SetFilePointerEx(
                target, position, ctypes.byref(result_position), 0
            ):
                raise OSError(ctypes.windll.kernel32.GetLastError(), "Cannot seek target disk")

            source_buffer = ctypes.create_string_buffer(count)
            target_buffer = ctypes.create_string_buffer(count)
            source_bytes = ctypes.c_ulong(0)
            target_bytes = ctypes.c_ulong(0)
            if not ctypes.windll.kernel32.ReadFile(
                source, source_buffer, count, ctypes.byref(source_bytes), None
            ):
                raise OSError(ctypes.windll.kernel32.GetLastError(), "Cannot verify source disk")
            if not ctypes.windll.kernel32.ReadFile(
                target, target_buffer, count, ctypes.byref(target_bytes), None
            ):
                raise OSError(ctypes.windll.kernel32.GetLastError(), "Cannot verify target disk")

            source_data = bytes(source_buffer[: source_bytes.value])
            target_data = bytes(target_buffer[: target_bytes.value])
            if hashlib.sha256(source_data).digest() != hashlib.sha256(target_data).digest():
                raise RuntimeError("Post-write verification failed")
            position += count
            progress_callback(position, source_length)
    finally:
        ctypes.windll.kernel32.CloseHandle(source)
        if target:
            ctypes.windll.kernel32.CloseHandle(target)


class DiskClonerApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Disk Cloner 1.0.0")
        self.geometry("760x470")
        self.resizable(False, False)

        self.disks = []
        self.stop_event = threading.Event()

        warning = (
            "RAW disk cloning overwrites the complete target disk.\n"
            "The target is permanently destroyed. Back up its data first."
        )
        tk.Label(self, text=warning, fg="#b00020", justify="left", font=("Segoe UI", 10, "bold")).pack(
            pady=(10, 8), padx=20, anchor="w"
        )

        form = tk.Frame(self)
        form.pack(fill="x", padx=20)

        tk.Label(form, text="Source disk").grid(row=0, column=0, sticky="w")
        self.source = ttk.Combobox(form, width=78, state="readonly")
        self.source.grid(row=1, column=0, sticky="w")

        tk.Label(form, text="Target disk").grid(row=2, column=0, sticky="w", pady=(10, 0))
        self.target = ttk.Combobox(form, width=78, state="readonly")
        self.target.grid(row=3, column=0, sticky="w")

        buttons = tk.Frame(self)
        buttons.pack(fill="x", padx=20, pady=12)
        tk.Button(buttons, text="Refresh", command=self.refresh).pack(side="left")
        self.clone_button = tk.Button(
            buttons, text="Start clone", command=self.start_clone, bg="#b00020", fg="white"
        )
        self.clone_button.pack(side="right")
        self.cancel_button = tk.Button(
            buttons, text="Cancel", command=self.stop_event.set, state="disabled"
        )
        self.cancel_button.pack(side="right", padx=8)

        self.progress = ttk.Progressbar(self, orient="horizontal", mode="determinate")
        self.progress.pack(fill="x", padx=20, pady=(5, 4))
        self.status = tk.StringVar(value="Checking Windows disk information...")
        tk.Label(self, textvariable=self.status, justify="left").pack(fill="x", padx=20)

        self.refresh()

    def refresh(self):
        self.status.set("Reading disk information...")
        self.update_idletasks()
        self.disks = list_disks()
        source_values = []
        target_values = []
        for disk in self.disks:
            label = (
                f"Disk {disk['number']} — {disk['name']} — {format_size(disk['size'])} "
                f"— {disk['bus']}"
            )
            if not disk["is_system"] and not disk["is_boot"]:
                source_values.append(label)
            if not disk["is_system"] and not disk["is_boot"]:
                target_values.append(label)
            else:
                label += " — SYSTEM/BOOT, blocked"

        self.source["values"] = source_values
        self.target["values"] = target_values
        if source_values:
            self.source.current(0)
        if target_values:
            self.target.current(0)
        self.status.set(
            f"{len(self.disks)} disk(s) found. System and boot disks are excluded."
            if self.disks
            else "No disk information available."
        )

    def selected_disk(self, combobox):
        label = combobox.get()
        for disk in self.disks:
            if str(disk["number"]) == label.split(" — ", 1)[0].replace("Disk ", ""):
                return disk
        return None

    def start_clone(self):
        source = self.selected_disk(self.source)
        target = self.selected_disk(self.target)
        if not source or not target:
            messagebox.showerror("Disk Cloner", "Select a source and target disk.")
            return
        if source["number"] == target["number"]:
            messagebox.showerror("Disk Cloner", "Source and target must be different.")
            return
        if target["is_system"] or target["is_boot"]:
            messagebox.showerror("Disk Cloner", "System and boot disks cannot be targets.")
            return
        if source["is_system"] or source["is_boot"]:
            messagebox.showerror("Disk Cloner", "System and boot disks cannot be sources.")
            return
        if target["size"] < source["size"]:
            messagebox.showerror(
                "Disk Cloner",
                f"Target disk is too small: {format_size(target['size'])} < "
                f"{format_size(source['size'])}",
            )
            return
        if not is_elevated():
            messagebox.showerror(
                "Disk Cloner",
                "Administrator rights are required. Restart the program as Administrator.",
            )
            return

        if not messagebox.askyesno(
            "Confirm destructive operation",
            f"Overwrite the entire DISK {target['number']} ({target['name']})?\n\n"
            f"It will contain the clone of DISK {source['number']}.\n"
            "ALL DATA ON THE TARGET WILL BE LOST.",
        ):
            return
        typed = tk.simpledialog.askstring(
            "Final confirmation",
            f"Type ERASE TARGET {target['number']} to continue:",
        )
        if typed != f"ERASE TARGET {target['number']}":
            messagebox.showinfo("Disk Cloner", "Operation cancelled.")
            return

        self.stop_event.clear()
        self.clone_button.config(state="disabled")
        self.cancel_button.config(state="normal")
        self.progress["value"] = 0
        threading.Thread(
            target=self.run_clone,
            args=(source["number"], target["number"]),
            daemon=True,
        ).start()

    def run_clone(self, source_number, target_number):
        try:
            clone_disk(
                source_number,
                target_number,
                lambda current, total: self.after(
                    0, self.update_progress, current, total
                ),
                self.stop_event,
            )
            self.after(0, self.clone_finished, None)
        except Exception as exc:
            self.after(0, self.clone_finished, exc)

    def update_progress(self, current, total):
        percent = current * 100 / total
        self.progress["value"] = percent
        self.status.set(f"Cloning: {percent:.1f}% ({format_size(current)} / {format_size(total)})")

    def clone_finished(self, error):
        self.clone_button.config(state="normal")
        self.cancel_button.config(state="disabled")
        if error is None:
            self.status.set("Clone complete and verified.")
            messagebox.showinfo("Disk Cloner", "Clone complete. Target data is verified.")
        elif isinstance(error, InterruptedError):
            self.status.set("Cloning cancelled.")
            messagebox.showwarning("Disk Cloner", "Cloning was cancelled.")
        else:
            self.status.set(f"Error: {error}")
            messagebox.showerror("Disk Cloner", str(error))


if __name__ == "__main__":
    import tkinter.simpledialog

    app = DiskClonerApp()
    app.mainloop()

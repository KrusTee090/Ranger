
import wmi
from datetime import datetime


class HardwareMonitor:

    def __init__(self):
        self.connection = wmi.WMI()
        self.errors = []

    # Safely retrieve hardware properties
    @staticmethod
    def safe_get(obj, attribute, default=None):

        try:
            value = getattr(obj, attribute, default)

            if isinstance(value, str):
                value = value.strip()

            return value if value is not None else default

        except Exception:
            return default

    # Safely execute WMI queries
    def safe_query(self, class_name):

        try:
            query = getattr(self.connection, class_name)
            return query()

        except Exception as error:

            self.errors.append({
                "source": class_name,
                "error": str(error)
            })

            return []

    @staticmethod
    def to_int(value):

        try:
            return int(value)

        except (ValueError, TypeError, OverflowError):
            return None

    # Convert bytes to GiB
    @staticmethod
    def to_gb(value):

        try:
            return round(int(value) / (1024 ** 3), 2)

        except (ValueError, TypeError, OverflowError):
            return None

    # Convert WMI date format
    @staticmethod
    def format_date(value):

        if not value:
            return None

        try:
            return datetime.strptime(
                str(value)[:14],
                "%Y%m%d%H%M%S"
            ).isoformat()

        except (ValueError, TypeError):
            return None

    # ==========================================
    # PROCESSOR INFORMATION
    # ==========================================

    def get_cpu_info(self):

        processors = []

        for cpu in self.safe_query("Win32_Processor"):

            processors.append({
                "name": self.safe_get(cpu, "Name"),
                "manufacturer": self.safe_get(
                    cpu, "Manufacturer"
                ),

                "physical_cores": self.to_int(
                    self.safe_get(cpu, "NumberOfCores")
                ),

                "logical_processors": self.to_int(
                    self.safe_get(
                        cpu, "NumberOfLogicalProcessors"
                    )
                ),

                "max_clock_mhz": self.to_int(
                    self.safe_get(cpu, "MaxClockSpeed")
                ),

                "reported_clock_mhz": self.to_int(
                    self.safe_get(cpu, "CurrentClockSpeed")
                ),

                "socket": self.safe_get(
                    cpu, "SocketDesignation"
                ),

                "address_width_bits": self.to_int(
                    self.safe_get(cpu, "AddressWidth")
                ),

                "l2_cache_kb": self.to_int(
                    self.safe_get(cpu, "L2CacheSize")
                ),

                "l3_cache_kb": self.to_int(
                    self.safe_get(cpu, "L3CacheSize")
                ),

                "status": self.safe_get(cpu, "Status")
            })

        return processors

    # ==========================================
    # MOTHERBOARD INFORMATION
    # ==========================================

    def get_motherboard_info(self):

        boards = []

        for board in self.safe_query("Win32_BaseBoard"):

            boards.append({
                "manufacturer": self.safe_get(
                    board, "Manufacturer"
                ),

                "model": self.safe_get(board, "Product"),
                "version": self.safe_get(board, "Version"),
                "status": self.safe_get(board, "Status")
            })

        return boards

    # ==========================================
    # PHYSICAL MEMORY INFORMATION
    # ==========================================

    def get_memory_info(self):

        modules = []
        total_bytes = 0
        known_capacities = 0

        memory_types = {
            20: "DDR",
            21: "DDR2",
            24: "DDR3",
            26: "DDR4",
            30: "LPDDR4",
            34: "DDR5",
            35: "LPDDR5"
        }

        for ram in self.safe_query("Win32_PhysicalMemory"):

            capacity = self.to_int(
                self.safe_get(ram, "Capacity")
            )

            if capacity is not None:
                total_bytes += capacity
                known_capacities += 1

            memory_type = self.to_int(
                self.safe_get(ram, "SMBIOSMemoryType")
            )

            modules.append({
                "manufacturer": self.safe_get(
                    ram, "Manufacturer"
                ),

                "part_number": self.safe_get(
                    ram, "PartNumber"
                ),

                "capacity_gib": self.to_gb(capacity),

                "memory_type": memory_types.get(
                    memory_type, "Unknown"
                ),

                "reported_speed": self.to_int(
                    self.safe_get(ram, "Speed")
                ),

                "configured_speed": self.to_int(
                    self.safe_get(
                        ram, "ConfiguredClockSpeed"
                    )
                ),

                "slot": self.safe_get(
                    ram, "DeviceLocator"
                ),

                "bank": self.safe_get(
                    ram, "BankLabel"
                ),

                "configured_voltage_mv": self.to_int(
                    self.safe_get(
                        ram, "ConfiguredVoltage"
                    )
                )
            })

        return {
            "total_installed_gib": (
                self.to_gb(total_bytes)
                if modules and known_capacities == len(modules)
                else None
            ),

            "installed_modules": len(modules),
            "modules": modules
        }

    # ==========================================
    # GRAPHICS CARD INFORMATION
    # ==========================================

    def get_gpu_info(self):

        graphics_cards = []

        for gpu in self.safe_query(
            "Win32_VideoController"
        ):

            graphics_cards.append({
                "name": self.safe_get(gpu, "Name"),

                "manufacturer": self.safe_get(
                    gpu, "AdapterCompatibility"
                ),

                "video_processor": self.safe_get(
                    gpu, "VideoProcessor"
                ),

                "driver_version": self.safe_get(
                    gpu, "DriverVersion"
                ),

                "driver_date": self.format_date(
                    self.safe_get(gpu, "DriverDate")
                ),

                "resolution_width": self.to_int(
                    self.safe_get(
                        gpu, "CurrentHorizontalResolution"
                    )
                ),

                "resolution_height": self.to_int(
                    self.safe_get(
                        gpu, "CurrentVerticalResolution"
                    )
                ),

                "refresh_rate_hz": self.to_int(
                    self.safe_get(gpu, "CurrentRefreshRate")
                ),

                "status": self.safe_get(gpu, "Status")
            })

        return graphics_cards

    # ==========================================
    # PHYSICAL STORAGE INFORMATION
    # ==========================================

    def get_storage_info(self):

        drives = []

        for disk in self.safe_query("Win32_DiskDrive"):

            partitions = []
            drive_letters = []

            # Map physical disks to partitions
            try:

                associated_partitions = disk.associators(
                    "Win32_DiskDriveToDiskPartition"
                )

                for partition in associated_partitions:

                    logical_drives = []

                    try:

                        associated_drives = (
                            partition.associators(
                                "Win32_LogicalDiskToPartition"
                            )
                        )

                        for logical in associated_drives:

                            letter = self.safe_get(
                                logical, "DeviceID"
                            )

                            if letter:
                                drive_letters.append(letter)

                            logical_drives.append({
                                "drive_letter": letter,

                                "volume_name": self.safe_get(
                                    logical, "VolumeName"
                                ),

                                "filesystem": self.safe_get(
                                    logical, "FileSystem"
                                ),

                                "capacity_gib": self.to_gb(
                                    self.safe_get(
                                        logical, "Size"
                                    )
                                ),

                                "free_gib": self.to_gb(
                                    self.safe_get(
                                        logical, "FreeSpace"
                                    )
                                )
                            })

                    except Exception as error:

                        self.errors.append({
                            "source": "LogicalDiskMapping",
                            "error": str(error)
                        })

                    partitions.append({
                        "partition": self.safe_get(
                            partition, "DeviceID"
                        ),

                        "capacity_gib": self.to_gb(
                            self.safe_get(partition, "Size")
                        ),

                        "logical_drives": logical_drives
                    })

            except Exception as error:

                self.errors.append({
                    "source": "DiskPartitionMapping",
                    "error": str(error)
                })

            interface = self.safe_get(
                disk, "InterfaceType"
            )

            pnp_id = self.safe_get(
                disk, "PNPDeviceID"
            )

            # USB identification based on WMI properties
            usb_detected = (
                str(interface).upper() == "USB"
                or str(pnp_id).upper().startswith("USBSTOR")
            )

            drives.append({
                "index": self.to_int(
                    self.safe_get(disk, "Index")
                ),

                "device_id": self.safe_get(
                    disk, "DeviceID"
                ),

                "model": self.safe_get(disk, "Model"),

                "manufacturer": self.safe_get(
                    disk, "Manufacturer"
                ),

                "interface": interface,

                "media_type": self.safe_get(
                    disk, "MediaType"
                ),

                "capacity_gib": self.to_gb(
                    self.safe_get(disk, "Size")
                ),

                "firmware_version": self.safe_get(
                    disk, "FirmwareRevision"
                ),

                "usb_detected": usb_detected,

                "drive_letters": sorted(
                    set(drive_letters)
                ),

                "status": self.safe_get(disk, "Status"),

                "partitions": partitions
            })

        return drives

    # ==========================================
    # USB DEVICE INFORMATION
    # ==========================================

    def get_usb_info(self):

        devices = []

        for device in self.safe_query(
            "Win32_PnPEntity"
        ):

            device_id = self.safe_get(
                device, "PNPDeviceID", ""
            )

            normalized_id = str(device_id).upper()

            if not normalized_id.startswith(
                ("USB\\", "USBSTOR\\")
            ):
                continue

            present = self.safe_get(device, "Present")

            if present is False:
                continue

            devices.append({
                "name": self.safe_get(device, "Name"),

                "manufacturer": self.safe_get(
                    device, "Manufacturer"
                ),

                "device_id": device_id,

                "device_class": self.safe_get(
                    device, "PNPClass"
                ),

                "service": self.safe_get(
                    device, "Service"
                ),

                "present": present,

                "status": self.safe_get(
                    device, "Status"
                ),

                "error_code": self.to_int(
                    self.safe_get(
                        device, "ConfigManagerErrorCode"
                    )
                )
            })

        return devices

    # ==========================================
    # BIOS INFORMATION
    # ==========================================

    def get_bios_info(self):

        bios_list = []

        for bios in self.safe_query("Win32_BIOS"):

            bios_list.append({
                "manufacturer": self.safe_get(
                    bios, "Manufacturer"
                ),

                "version": self.safe_get(
                    bios, "SMBIOSBIOSVersion"
                ),

                "release_date": self.format_date(
                    self.safe_get(bios, "ReleaseDate")
                ),

                "smbios_major_version": self.to_int(
                    self.safe_get(
                        bios, "SMBIOSMajorVersion"
                    )
                ),

                "smbios_minor_version": self.to_int(
                    self.safe_get(
                        bios, "SMBIOSMinorVersion"
                    )
                ),

                "status": self.safe_get(bios, "Status")
            })

        return bios_list

    # ==========================================
    # OPERATING SYSTEM INFORMATION
    # ==========================================

    def get_os_info(self):

        systems = []

        for os in self.safe_query(
            "Win32_OperatingSystem"
        ):

            systems.append({
                "name": self.safe_get(os, "Caption"),
                "version": self.safe_get(os, "Version"),

                "build_number": self.safe_get(
                    os, "BuildNumber"
                ),

                "architecture": self.safe_get(
                    os, "OSArchitecture"
                ),

                "installation_date": self.format_date(
                    self.safe_get(os, "InstallDate")
                ),

                "last_boot_time": self.format_date(
                    self.safe_get(os, "LastBootUpTime")
                ),

                "system_drive": self.safe_get(
                    os, "SystemDrive"
                ),

                "windows_directory": self.safe_get(
                    os, "WindowsDirectory"
                )
            })

        return systems

    # ==========================================
    # COMPLETE HARDWARE INVENTORY
    # ==========================================

    def get_all_hardware(self):

        self.errors = []

        hardware = {
            "timestamp": datetime.now()
            .astimezone().isoformat(),

            "cpu": self.get_cpu_info(),
            "motherboard": self.get_motherboard_info(),
            "memory": self.get_memory_info(),
            "gpu": self.get_gpu_info(),
            "storage": self.get_storage_info(),
            "usb_devices": self.get_usb_info(),
            "bios": self.get_bios_info(),
            "operating_system": self.get_os_info()
        }

        hardware["errors"] = self.errors.copy()

        return hardware

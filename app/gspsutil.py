"""
A Wrapper class for psutil to provide system and process utilities.
"""
import psutil
import os
import subprocess
import json
import time
import logging

WINDOWS_NT = 1
UNIX_LIKE = 2

class GSPSUtil:
    """
    A wrapper class for psutil to provide system and process utilities.
    """
    logging.basicConfig(level=logging.INFO,
                        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
                        filename='gspsutil.log',
                        filemode='a')

    def __init__(self):
        self.logger = logging.getLogger("GSPSUtil")
        self.os_type = WINDOWS_NT if os.name == 'nt' else UNIX_LIKE
        self.logger.debug(f"Initialized GSPSUtil on {'Windows' if self.os_type == WINDOWS_NT else 'Unix-like'} OS") 

    def get_cpu_usage(self):
        """
        Get the current CPU usage percentage.
        """
        try:
            cpu_usage = psutil.cpu_percent(interval=1)
            return cpu_usage
        except Exception as e:
            self.logger.error(f"Error getting CPU usage: {e}")
            return None

    def get_memory_info(self):
        """
        Get the current memory usage information.
        """
        try:
            memory = psutil.virtual_memory()
            return memory.total, memory.available, memory.used, memory.percent
        except Exception as e:
            self.logger.error(f"Error getting memory info: {e}")
            return None

    def get_process_info(self, pid=None):
        """
        Get information about a specific process by PID.
        If no PID is provided, get info for the current process.
        """
        try:
            if pid is None:
                pid = os.getpid()
            process = psutil.Process(pid)
            return {
                "pid": process.pid,
                "name": process.name(),
                "status": process.status(),
                "cpu_usage": process.cpu_percent(interval=1),
                "memory_info": process.memory_info(),
            }
        except psutil.NoSuchProcess:
            self.logger.error(f"No such process with PID: {pid}")
            return None
        except Exception as e:
            self.logger.error(f"Error getting process info: {e}")
            return None
        
    def get_disk_usage(self, path='/'):
        """
        Get disk usage statistics about the given path.
        """
        self.logger.debug(f"Getting disk usage for path: {path}")
        try:
            usage = psutil.disk_usage(path)
            return usage
        except Exception as e:
            self.logger.error(f"Error getting disk usage for path {path}: {e}")
            return None 
            
    def get_disk_partition_usages(self):  
        """
        Get all disk partitions.
        """
        
        try:
            return psutil.disk_partitions(all=False)
        except Exception as e:
            self.logger.error(f"Error getting disk partitions: {e}")
            return []
        
    def get_disk_io_counters(self):
        """
        Get disk I/O statistics.
        """
        try:
            io_counters = psutil.disk_io_counters()
            return io_counters
        except Exception as e:
            self.logger.error(f"Error getting disk I/O counters: {e}")
            return None
        
    def get_iop_persecond(self, interval=1):
        try:
            start_counters= self.get_disk_io_counters()
            time.sleep(interval)
            end_counters = self.get_disk_io_counters()
            read_io_persecond = end_counters.read_count - start_counters.read_count
            write_io_persecond = end_counters.write_count - start_counters.write_count
            return read_io_persecond, write_io_persecond
        
        except Exception as e:
            self.logger.error(f"Error getting disk tiocounters: {e}")
            return 0, 0 

    def get_disk_throughput(self, interval=1):
        """
        Get disk throughput (read and write Megabytes per second).
        """
        try:
            io_start = self.get_disk_io_counters()
            time.sleep(interval)
            io_end = self.get_disk_io_counters()
            read_mb = (io_end.read_bytes - io_start.read_bytes) / (1024 * 1024) 
            write_mb = (io_end.write_bytes - io_start.write_bytes) / (1024 * 1024) 
            read_throughput = read_mb / interval
            write_throughput = write_mb / interval
            total_throughput = read_throughput + write_throughput
            return read_throughput, write_throughput, total_throughput
        except Exception as e:
            self.logger.error(f"Error getting disk throughput: {e}")
            return None

    def get_lsblk(self):
        """
        Retrieves a dictionary of all block devices and their partition sizes in bytes
        using the lsblk command with JSON output.
        """
        try:
            result = subprocess.run(
                ["lsblk", "-J", "-b", "-o", "NAME,SIZE,TYPE"],
                capture_output=True,
                check=True,
                text=True
            )
            data = json.loads(result.stdout)

            partitions_list = []
            def extract_partitions(devices):
                for device in devices:
                    # Store main disk size and then iterate through children (partitions)
                    # only include partitions that are of type 'part' to avoid including disks as partitions
                    # or lvm volumes that may be listed as children of disks but are not actual partitions
                    #if device['type'] == 'part' or (device['type'] in ('lvm', 'crypt') and device.get('mountpoint') is not None):
                    if device['type'] == 'disk':
                        partitions_list.append({
                            'name': device['name'],
                            'size': device['size'],
                            'type': device['type']
                        })
                    # Recursively check for children devices (partitions)
                    if 'children' in device:
                        extract_partitions(device['children'])
            extract_partitions(data['blockdevices'])
            return partitions_list
        except subprocess.CalledProcessError as e:
            self.logger.error(f"Error running lsblk command: {e}")
            return []
        except json.JSONDecodeError as e:
            self.logger.error(f"Error parsing JSON output: {e}")
            return []

    def get_cpu_usage(self, interval=1):
        """
        Get CPU usage.
        """
        try:
            cpu_time = psutil.cpu_times_percent(interval=interval)
            user_usage = cpu_time.user
            sys_usage = cpu_time.system
            if hasattr(cpu_time, 'iowait'):
                iowait_idle = cpu_time.iowait
            else:
                iowait_idle = cpu_time.idle
            return user_usage, sys_usage, iowait_idle

        except Exception as e:
            self.logger.error(f"Error getting CPU usage over time: {e}")
            return None
              
    

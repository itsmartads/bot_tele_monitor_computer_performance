import logging
from typing import List, Dict, Any, Optional, Tuple
from pyzabbix import ZabbixAPI
from datetime import datetime, timezone, timedelta
import time
import json

logger = logging.getLogger(__name__)


class ZabbixHandler:

    def __init__(self, server: str, user: str, password: str):
        self.server = server
        self.user = user
        self.password = password
        self.zapi = None
        self.connected = False
        self.vn_tz = timezone(timedelta(hours=7))

    def get_vn_time(self, format_str='%Y-%m-%d %H:%M:%S'):
        """Get current time in Vietnam timezone"""
        return datetime.now(self.vn_tz).strftime(format_str)

    def connect(self) -> bool:
        try:
            self.zapi = ZabbixAPI(self.server)
            self.zapi.login(self.user, self.password)
            self.connected = True
            logger.info(f"Da ket noi toi Zabbix: {self.server}")
            return True
        except Exception as e:
            logger.error(f"Loi ket noi toi Zabbix: {e}")
            self.connected = False
            return False

    def disconnect(self):
        if self.zapi:
            try:
                self.zapi.user.logout()
                logger.info("Da dong ket noi toi Zabbix")
            except Exception as e:
                logger.error(f"Loi khi dong ket noi toi Zabbix: {e}")
        self.connected = False

    def get_all_host_groups(self) -> Dict[str, Any]:
        """Lay tat ca host groups tu Zabbix"""
        try:
            # FORCE RECONNECT để lấy dữ liệu mới nhất
            logger.info("Reconnecting to Zabbix to fetch fresh group data...")
            self.disconnect()

            if not self.connect():
                logger.error("Không thể kết nối lại Zabbix")
                return {}

            groups = self.zapi.hostgroup.get(
                output=["groupid", "name"],
                selectHosts=["hostid", "host", "name"]
            )

            result = {group['name']: group for group in groups}
            logger.info(f"Da lay {len(groups)} host groups tu Zabbix (fresh data)")

            return result

        except Exception as e:
            logger.error(f"Loi khi lay host groups: {e}")
            return {}

    def get_hosts_by_group(self, group_name: str) -> Dict[str, Any]:
        """Lay danh sach hosts theo group name"""
        try:
            # FORCE RECONNECT
            logger.info(f"Reconnecting to fetch fresh data for group: {group_name}")
            self.disconnect()

            if not self.connect():
                return {}

            groups = self.get_all_host_groups()

            if group_name not in groups:
                logger.warning(f"Khong tim thay group: {group_name}")
                return {}

            group = groups[group_name]
            hosts_in_group = group.get('hosts', [])

            # Convert to dict format
            result = {}
            for host in hosts_in_group:
                result[host['hostid']] = {
                    'hostid': host['hostid'],
                    'host': host['host'],
                    'name': host.get('name', host['host']),
                    'status': '0'  # Assumed enabled
                }

            logger.info(f"Group '{group_name}' co {len(result)} hosts")
            return result

        except Exception as e:
            logger.error(f"Loi khi lay hosts theo group {group_name}: {e}")
            return {}

    def get_all_hosts(self) -> Dict[str, Any]:
        try:
            # FORCE RECONNECT nếu connection đã cũ
            if not self.connected:
                self.connect()
            else:
                # Reconnect để lấy data mới
                logger.info("Refreshing Zabbix connection...")
                self.disconnect()
                self.connect()

            hosts = self.zapi.host.get(
                output=["hostid", "host", "name", "status"],
                monitored_hosts=True
            )

            result = {host['hostid']: host for host in hosts}

            logger.info(f"Da lay {len(hosts)} hosts tu Zabbix (fresh data)")
            return result

        except Exception as e:
            logger.error(f"Loi khi lay hosts: {e}")
            return {}

    def _parse_disk_info_from_items(self, items: List[Dict], hostname: str) -> Tuple[List[Dict], Dict]:
        """Parse disk information from items and consolidate Zabbix Server disks"""
        disk_items = []
        disk_patterns = ['vfs.fs.dependent.size[', 'vfs.fs.size[']
        disk_data_patterns = ['vfs.fs.dependent[', 'vfs.fs.get']

        for item in items:
            key = item.get('key_', '')
            for pattern in disk_patterns:
                if pattern in key:
                    disk_items.append(item)
                    break

        filesystems = {}
        disk_data_items = {}

        for item in disk_items:
            try:
                key = item['key_']
                value = item.get('lastvalue')

                if value is None:
                    continue

                if 'vfs.fs.dependent[' in key and ',data]' in key and value:
                    try:
                        data = json.loads(value)
                        fsname = data.get('fsname', '')
                        if fsname:
                            disk_data_items[fsname] = data
                    except json.JSONDecodeError:
                        continue

                if '[' in key and ']' in key:
                    content = key.split('[')[1].split(']')[0]
                    parts = content.split(',')

                    if len(parts) >= 2:
                        fs = parts[0].strip().strip('"').strip("'")
                        metric_type = parts[1].strip()

                        if metric_type not in ['total', 'used', 'free', 'pused', 'pfree']:
                            continue

                        if fs not in filesystems:
                            filesystems[fs] = {}

                        try:
                            filesystems[fs][metric_type] = float(value)
                        except (ValueError, TypeError):
                            filesystems[fs][metric_type] = value
            except Exception as e:
                logger.debug(f"Error parsing disk item: {e}")
                continue

        disk_info = []

        # Special handling for Zabbix Server
        if "Zabbix" in hostname or "zabbix" in hostname.lower():
            total_size = 0
            used_size = 0
            free_size = 0

            for fs, metrics in filesystems.items():
                total = metrics.get('total', 0)
                used = metrics.get('used', 0)
                free = metrics.get('free', 0)

                if isinstance(total, (int, float)) and total > 0:
                    total_size += total
                    used_size += used if isinstance(used, (int, float)) else 0
                    free_size += free if isinstance(free, (int, float)) else 0

            if total_size > 0:
                total_gb = total_size / (1024 ** 3)
                used_gb = used_size / (1024 ** 3)
                free_gb = free_size / (1024 ** 3)
                used_percent = (used_size / total_size) * 100 if total_size > 0 else 0

                disk_info.append({
                    'filesystem': '/',
                    'total': f"{total_gb:.2f} GB",
                    'used': f"{used_gb:.2f} GB",
                    'free': f"{free_gb:.2f} GB",
                    'pused': f"{used_percent:.2f}%",
                    'total_bytes': total_size,
                    'used_bytes': used_size,
                    'free_bytes': free_size
                })
        else:
            for fs, metrics in filesystems.items():
                total = metrics.get('total', 0)
                used = metrics.get('used', 0)
                free = metrics.get('free', 0)
                pused = metrics.get('pused', 0)

                if isinstance(total, (int, float)) and total > 0:
                    total_gb = total / (1024 ** 3)
                    used_gb = used / (1024 ** 3) if isinstance(used, (int, float)) and used > 0 else 0
                    free_gb = free / (1024 ** 3) if isinstance(free, (int, float)) and free > 0 else 0

                    if not pused and total > 0 and used > 0:
                        pused = (used / total) * 100

                    fs_display = fs
                    if fs.startswith('"') and fs.endswith('"'):
                        fs_display = fs[1:-1]

                    disk_info.append({
                        'filesystem': fs_display,
                        'total': f"{total_gb:.2f} GB",
                        'used': f"{used_gb:.2f} GB",
                        'free': f"{free_gb:.2f} GB",
                        'pused': f"{pused:.2f}%" if isinstance(pused, (int, float)) else str(pused),
                        'total_bytes': total,
                        'used_bytes': used,
                        'free_bytes': free
                    })

        return disk_info, filesystems

    def get_host_alerts(self, host_id: str, threshold: int = 80) -> List[Dict]:
        alerts = []

        try:
            if not self.connected:
                self.connect()

            # Lấy thông tin host trực tiếp
            hosts = self.get_all_hosts()
            host_info = hosts.get(host_id)

            if not host_info:
                return alerts

            host_name = host_info.get('name', host_info.get('host', 'Unknown'))

            items = self.zapi.item.get(
                hostids=host_id,
                output=["itemid", "name", "key_", "lastvalue", "lastclock"],
                monitored=True
            )

            logger.info(f"Dang kiem tra canh bao cho host: {host_name}, Tong items: {len(items)}")

            # Detect OS type
            os_type = self._detect_os_type(items)
            logger.debug(f"Detected OS type for {host_name}: {os_type}")

            disk_info, _ = self._parse_disk_info_from_items(items, host_name)
            disk_data_map = {d['filesystem']: d for d in disk_info}

            # 1. CPU
            cpu_total_items = []
            for item in items:
                key = item.get('key_', '')
                if 'system.cpu.util' in key:
                    if 'system.cpu.util[' not in key or ('system.cpu.util[' in key and
                                                         (key.endswith(']') or key.endswith(',]')) and
                                                         'idle' not in key and 'user' not in key and 'system' not in key):
                        cpu_total_items.append(item)

            for cpu_item in cpu_total_items:
                try:
                    if cpu_item.get('lastvalue'):
                        cpu_value = float(cpu_item['lastvalue'])
                        if cpu_value > threshold:
                            alerts.append({
                                'hostname': host_name,
                                'type': 'CPU',
                                'problem': f'CPU su dung > {threshold}%',
                                'value': f'{cpu_value:.1f}%',
                                'severity': 4,
                                'timestamp': datetime.fromtimestamp(int(cpu_item['lastclock'])).strftime(
                                    '%Y-%m-%d %H:%M:%S'),
                                'threshold': threshold
                            })
                            logger.info(f"Phat hien CPU > {threshold}%: {cpu_value:.1f}%")
                except (ValueError, TypeError):
                    continue

            # 2. RAM - SỬA LẠI ĐỂ PHÁT HIỆN CHO CẢ LINUX VÀ WINDOWS
            ram_items = [item for item in items if
                         'vm.memory' in item['key_'].lower() or 'memory' in item['key_'].lower()]

            # Lấy Total Memory
            ram_total_patterns = ['vm.memory.size[total]', 'vm.memory.size[,total]']
            ram_total_bytes = self._find_item_value(ram_items, ram_total_patterns, ['pused', 'pfree', 'pavailable'])

            ram_used_bytes = 0
            ram_available_bytes = 0

            if os_type == 'linux':
                # LINUX: Dùng available để tính used
                # used = total - available
                ram_available_patterns = ['vm.memory.size[available]', 'vm.memory.size[,available]']
                ram_available_bytes = self._find_item_value(ram_items, ram_available_patterns)

                if ram_total_bytes > 0 and ram_available_bytes > 0:
                    ram_used_bytes = ram_total_bytes - ram_available_bytes

                logger.debug(
                    f"Linux RAM: total={ram_total_bytes / (1024 ** 3):.2f}GB, available={ram_available_bytes / (1024 ** 3):.2f}GB, used={ram_used_bytes / (1024 ** 3):.2f}GB")

            elif os_type == 'windows':
                # WINDOWS: Có used trực tiếp
                ram_used_patterns = ['vm.memory.size[used]', 'vm.memory.size[,used]']
                ram_used_bytes = self._find_item_value(ram_items, ram_used_patterns, ['pused'])

                logger.debug(
                    f"Windows RAM: total={ram_total_bytes / (1024 ** 3):.2f}GB, used={ram_used_bytes / (1024 ** 3):.2f}GB")

            else:
                # UNKNOWN OS: Thử cả hai cách
                ram_used_patterns = ['vm.memory.size[used]', 'vm.memory.size[,used]']
                ram_used_bytes = self._find_item_value(ram_items, ram_used_patterns, ['pused'])

                ram_available_patterns = ['vm.memory.size[available]', 'vm.memory.size[,available]']
                ram_available_bytes = self._find_item_value(ram_items, ram_available_patterns)

                if ram_available_bytes > 0 and ram_total_bytes > 0:
                    # Có available -> giống Linux
                    ram_used_bytes = ram_total_bytes - ram_available_bytes

            # Tính phần trăm và kiểm tra threshold
            if ram_total_bytes > 0 and ram_used_bytes > 0:
                ram_percent = (ram_used_bytes / ram_total_bytes) * 100

                logger.debug(f"RAM percentage for {host_name}: {ram_percent:.2f}%")

                if ram_percent > threshold:
                    alerts.append({
                        'hostname': host_name,
                        'type': 'RAM',
                        'problem': f'RAM su dung > {threshold}%',
                        'value': f'{ram_percent:.1f}%',
                        'severity': 4,
                        'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                        'threshold': threshold
                    })
                    logger.info(f"Phat hien RAM > {threshold}%: {ram_percent:.1f}%")
            else:
                logger.warning(f"Khong tinh duoc RAM % cho {host_name}: total={ram_total_bytes}, used={ram_used_bytes}")

            # 4. PROCESS
            process_cpu_items = [item for item in items if 'proc.cpu.util[' in item['key_']]

            for proc_item in process_cpu_items:
                try:
                    if proc_item.get('lastvalue'):
                        proc_value = float(proc_item['lastvalue'])
                        if proc_value > threshold:
                            key = proc_item['key_']
                            name = proc_item.get('name', '')

                            process_name = 'Unknown'
                            if '[' in key and ']' in key:
                                content = key.split('[')[1].split(']')[0]
                                process_name = content.split(',')[0] if ',' in content else content
                            elif 'Process' in name:
                                process_name = name.replace('CPU utilization of process ', '').replace('Process ',
                                                                                                       '').replace(
                                    ' CPU utilization', '')

                            alerts.append({
                                'hostname': host_name,
                                'type': 'PROCESS',
                                'problem': f'Process "{process_name}" CPU > {threshold}%',
                                'value': f'{proc_value:.1f}%',
                                'severity': 3,
                                'timestamp': datetime.fromtimestamp(int(proc_item['lastclock'])).strftime(
                                    '%Y-%m-%d %H:%M:%S'),
                                'threshold': threshold,
                                'process_name': process_name
                            })
                            logger.info(f"Phat hien Process {process_name} CPU > {threshold}%: {proc_value:.1f}%")
                except (ValueError, TypeError):
                    continue

            process_mem_items = [item for item in items if 'proc.mem[' in item['key_']]

            for proc_item in process_mem_items:
                try:
                    if proc_item.get('lastvalue'):
                        proc_value = float(proc_item['lastvalue'])
                        if proc_value > threshold:
                            key = proc_item['key_']
                            name = proc_item.get('name', '')

                            process_name = 'Unknown'
                            if '[' in key and ']' in key:
                                content = key.split('[')[1].split(']')[0]
                                process_name = content.split(',')[0] if ',' in content else content
                            elif 'Process' in name:
                                process_name = name.replace('Memory utilization of process ', '').replace('Process ',
                                                                                                          '').replace(
                                    ' memory utilization', '')

                            alerts.append({
                                'hostname': host_name,
                                'type': 'PROCESS',
                                'problem': f'Process "{process_name}" Memory > {threshold}%',
                                'value': f'{proc_value:.1f}%',
                                'severity': 3,
                                'timestamp': datetime.fromtimestamp(int(proc_item['lastclock'])).strftime(
                                    '%Y-%m-%d %H:%M:%S'),
                                'threshold': threshold,
                                'process_name': process_name
                            })
                            logger.info(f"Phat hien Process {process_name} Memory > {threshold}%: {proc_value:.1f}%")
                except (ValueError, TypeError):
                    continue

            logger.info(f"Tong {len(alerts)} canh bao cho {host_name}")

            return alerts

        except Exception as e:
            logger.error(f"Loi khi lay alerts cho host {host_id}: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return []

    def get_all_alerts(self, threshold: int = 80) -> List[Dict]:
        all_alerts = []

        try:
            hosts = self.get_all_hosts()
            total_hosts = len(hosts)

            logger.info(f"Bat dau kiem tra canh bao cho {total_hosts} hosts...")

            for idx, host_id in enumerate(hosts.keys(), 1):
                try:
                    logger.info(f"Kiem tra host {idx}/{total_hosts}: {hosts[host_id].get('name')}")
                    host_alerts = self.get_host_alerts(host_id, threshold)
                    all_alerts.extend(host_alerts)
                    time.sleep(0.1)
                except Exception as e:
                    logger.error(f"Loi khi xu ly host {host_id}: {e}")
                    continue

            logger.info(f"Tong ket canh bao: {len(all_alerts)} canh bao")

            return all_alerts

        except Exception as e:
            logger.error(f"Loi khi lay tat ca alerts: {e}")
            return []

    def _find_item_by_patterns(self, items: List[Dict], patterns: List[str], exclude_patterns: List[str] = None) -> \
            Optional[Dict]:
        exclude_patterns = exclude_patterns or []
        for pattern in patterns:
            for item in items:
                key = item['key_']
                if pattern in key:
                    if not any(ex in key for ex in exclude_patterns):
                        if item.get('lastvalue') is not None:
                            return item
        return None

    def _find_item_value(self, items: List[Dict], patterns: List[str], exclude_patterns: List[str] = None) -> float:
        item = self._find_item_by_patterns(items, patterns, exclude_patterns)
        if item:
            try:
                return float(item['lastvalue'])
            except (ValueError, TypeError):
                pass
        return 0.0

    def _detect_os_type(self, items: List[Dict]) -> str:
        """Detect OS type from items"""
        for item in items:
            key = item.get('key_', '')
            if 'system.sw.os' in key and item.get('lastvalue'):
                value = item['lastvalue'].lower()
                if 'linux' in value:
                    return 'linux'
                elif 'windows' in value:
                    return 'windows'
        return 'unknown'

    def get_host_report(self, host_id: str) -> Dict[str, Any]:
        """Lay bao cao day du cho mot host"""
        report = {}

        try:
            if not self.connected:
                self.connect()

            # Lấy thông tin host trực tiếp
            hosts = self.get_all_hosts()
            host_info = hosts.get(host_id)

            if not host_info:
                return report

            host_name = host_info.get('name', host_info.get('host', 'Unknown'))
            report['hostname'] = host_name
            report['timestamp'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

            items = self.zapi.item.get(
                hostids=host_id,
                output=["itemid", "name", "key_", "lastvalue", "lastclock", "units"],
                monitored=True
            )

            os_type = self._detect_os_type(items)
            report['os_type'] = os_type

            # CPU
            cpu_keys = ['system.cpu.util', 'system.cpu.util[,system]']
            cpu_total = None
            for cpu_key in cpu_keys:
                cpu_total = next((item for item in items if cpu_key in item['key_']), None)
                if cpu_total and cpu_total.get('lastvalue') is not None:
                    report['cpu_total_usage'] = f"{float(cpu_total['lastvalue']):.1f}%"
                    break

            if not cpu_total:
                report['cpu_total_usage'] = 'N/A'

            # CPU cores
            cpu_cores = []
            seen_cores = set()

            for item in items:
                key = item['key_']
                if 'system.cpu.util[' in key and item.get('lastvalue') is not None:
                    try:
                        content = key.split('[')[1].split(']')[0]
                        parts = content.split(',')

                        if parts[0].isdigit():
                            core_num = int(parts[0])
                            if len(parts) == 1 or (len(parts) == 2 and not parts[1]):
                                if core_num not in seen_cores:
                                    seen_cores.add(core_num)
                                    cpu_cores.append({
                                        'core': str(core_num),
                                        'usage': f"{float(item['lastvalue']):.1f}%"
                                    })
                    except (ValueError, IndexError):
                        continue

            if cpu_cores:
                cpu_cores_sorted = sorted(cpu_cores, key=lambda x: int(x['core']))
                report['cpu_cores'] = cpu_cores_sorted[:16]

            # Load average
            load_values = {}
            if os_type == 'linux':
                for item in items:
                    key = item.get('key_', '')
                    value = item.get('lastvalue')
                    if value is not None and 'system.cpu.load' in key:
                        try:
                            if 'avg1' in key:
                                load_values['1m'] = f"{float(value):.2f}"
                            elif 'avg5' in key:
                                load_values['5m'] = f"{float(value):.2f}"
                            elif 'avg15' in key:
                                load_values['15m'] = f"{float(value):.2f}"
                        except (ValueError, TypeError):
                            continue

            if load_values:
                report[
                    'load_average'] = f"{load_values.get('1m', 'N/A')} / {load_values.get('5m', 'N/A')} / {load_values.get('15m', 'N/A')}"
            else:
                report['load_average'] = 'N/A'

            # CPU count
            cpu_num_keys = ['system.cpu.num',
                            'wmi.get[root/cimv2,"Select NumberOfLogicalProcessors from Win32_ComputerSystem"]']
            cpu_num = None
            for key in cpu_num_keys:
                cpu_num = next((item for item in items if item['key_'] == key), None)
                if cpu_num and cpu_num.get('lastvalue') is not None:
                    break

            if cpu_num and cpu_num.get('lastvalue') is not None:
                report['cpu_count'] = cpu_num['lastvalue']
            else:
                report['cpu_count'] = 'N/A'

            # RAM - XỬ LÝ RIÊNG CHO LINUX VÀ WINDOWS
            ram_items = [item for item in items if
                         'vm.memory' in item['key_'].lower() or 'memory' in item['key_'].lower()]

            # Lấy Total Memory
            ram_total_patterns = ['vm.memory.size[total]', 'vm.memory.size[,total]']
            ram_total_bytes = self._find_item_value(ram_items, ram_total_patterns, ['pused', 'pfree', 'pavailable'])

            ram_used_bytes = 0
            ram_free_bytes = 0
            ram_available_bytes = 0

            if os_type == 'linux':
                # LINUX: Dùng available để tính used
                # used = total - available
                ram_available_patterns = ['vm.memory.size[available]', 'vm.memory.size[,available]']
                ram_available_bytes = self._find_item_value(ram_items, ram_available_patterns)

                if ram_total_bytes > 0 and ram_available_bytes > 0:
                    ram_used_bytes = ram_total_bytes - ram_available_bytes
                    ram_free_bytes = ram_available_bytes  # Available ~ Free cho Linux

                logger.info(
                    f"Linux RAM: total={ram_total_bytes / (1024 ** 3):.2f}GB, available={ram_available_bytes / (1024 ** 3):.2f}GB, used={ram_used_bytes / (1024 ** 3):.2f}GB")

            elif os_type == 'windows':
                # WINDOWS: Có used và free trực tiếp
                ram_used_patterns = ['vm.memory.size[used]', 'vm.memory.size[,used]']
                ram_used_bytes = self._find_item_value(ram_items, ram_used_patterns, ['pused'])

                ram_free_patterns = ['vm.memory.size[free]', 'vm.memory.size[,free]']
                ram_free_bytes = self._find_item_value(ram_items, ram_free_patterns, ['pfree'])

                # Nếu không có free, tính từ total - used
                if ram_free_bytes <= 0 and ram_total_bytes > 0 and ram_used_bytes > 0:
                    ram_free_bytes = ram_total_bytes - ram_used_bytes

                logger.info(
                    f"Windows RAM: total={ram_total_bytes / (1024 ** 3):.2f}GB, used={ram_used_bytes / (1024 ** 3):.2f}GB, free={ram_free_bytes / (1024 ** 3):.2f}GB")

            else:
                # UNKNOWN OS: Thử cả hai cách
                ram_used_patterns = ['vm.memory.size[used]', 'vm.memory.size[,used]']
                ram_used_bytes = self._find_item_value(ram_items, ram_used_patterns, ['pused'])

                ram_available_patterns = ['vm.memory.size[available]', 'vm.memory.size[,available]']
                ram_available_bytes = self._find_item_value(ram_items, ram_available_patterns)

                if ram_available_bytes > 0:
                    # Có available -> giống Linux
                    if ram_total_bytes > 0:
                        ram_used_bytes = ram_total_bytes - ram_available_bytes
                    ram_free_bytes = ram_available_bytes
                else:
                    # Không có available -> thử free
                    ram_free_patterns = ['vm.memory.size[free]', 'vm.memory.size[,free]']
                    ram_free_bytes = self._find_item_value(ram_items, ram_free_patterns, ['pfree'])

                    if ram_free_bytes <= 0 and ram_total_bytes > 0 and ram_used_bytes > 0:
                        ram_free_bytes = ram_total_bytes - ram_used_bytes

            # Format output
            if ram_total_bytes > 0:
                report['ram_total'] = f"{ram_total_bytes / (1024 ** 3):.2f} GB"
                report['ram_total_bytes'] = ram_total_bytes
            else:
                report['ram_total'] = 'N/A'
                report['ram_total_bytes'] = 0

            if ram_used_bytes > 0:
                report['ram_used'] = f"{ram_used_bytes / (1024 ** 3):.2f} GB"
                report['ram_used_bytes'] = ram_used_bytes
            else:
                report['ram_used'] = 'N/A'
                report['ram_used_bytes'] = 0

            if ram_free_bytes > 0:
                report['ram_free'] = f"{ram_free_bytes / (1024 ** 3):.2f} GB"
                report['ram_free_bytes'] = ram_free_bytes
            else:
                report['ram_free'] = 'N/A'
                report['ram_free_bytes'] = 0

            # SWAP
            swap_items = [item for item in items if 'system.swap.size' in item['key_']]
            swap_total = self._find_item_by_patterns(swap_items, ['[total]', '[,total]'])
            swap_used = self._find_item_by_patterns(swap_items, ['[used]', '[,used]'], ['pused'])

            if swap_total and swap_total.get('lastvalue'):
                total_bytes = float(swap_total['lastvalue'])
                if total_bytes > 0:
                    total_gb = total_bytes / (1024 ** 3)
                    if swap_used and swap_used.get('lastvalue'):
                        used_bytes = float(swap_used['lastvalue'])
                        used_gb = used_bytes / (1024 ** 3)
                        used_percent = (used_bytes / total_bytes) * 100
                        report['swap'] = f"Có ({used_percent:.1f}%) - {used_gb:.2f} GB / {total_gb:.2f} GB"
                    else:
                        report['swap'] = f"Có - Tổng {total_gb:.2f} GB"
                else:
                    report['swap'] = "Khong"
            else:
                report['swap'] = "Khong"

            # DISK
            disk_info, _ = self._parse_disk_info_from_items(items, host_name)

            if disk_info:
                report['disks'] = disk_info
            else:
                report['disks'] = []

            # DISK I/O
            disk_read_patterns = ['vfs.dev.read', 'disk.read', 'io.read']
            disk_write_patterns = ['vfs.dev.write', 'disk.write', 'io.write']

            disk_read_items = [item for item in items if any(p in item['key_'].lower() for p in disk_read_patterns)]
            disk_write_items = [item for item in items if any(p in item['key_'].lower() for p in disk_write_patterns)]

            max_read = self._find_item_value(disk_read_items, disk_read_patterns)
            max_write = self._find_item_value(disk_write_items, disk_write_patterns)

            if max_read > 0 or max_write > 0:
                read_mb = max_read / (1024 ** 2) if max_read < 1e9 else max_read
                write_mb = max_write / (1024 ** 2) if max_write < 1e9 else max_write
                report['disk_io'] = f"Doc: {read_mb:.2f} MB/s, Ghi: {write_mb:.2f} MB/s"
            else:
                report['disk_io'] = 'N/A'

            # NETWORK
            net_interface_items = [item for item in items if
                                   'net.if.in[' in item['key_'] or 'net.if.out[' in item['key_']]

            total_in = 0
            total_out = 0

            for item in net_interface_items:
                try:
                    if item.get('lastvalue') is None:
                        continue
                    value = float(item['lastvalue'])
                    if 'net.if.in[' in item['key_']:
                        total_in += value
                    elif 'net.if.out[' in item['key_']:
                        total_out += value
                except (ValueError, TypeError):
                    continue

            if total_in > 0 or total_out > 0:
                in_mbps = (total_in * 8) / (1024 * 1024)
                out_mbps = (total_out * 8) / (1024 * 1024)
                report['network_bandwidth'] = f"IN: {in_mbps:.2f} Mbps, OUT: {out_mbps:.2f} Mbps"
            else:
                report['network_bandwidth'] = "N/A"

            # Network errors
            error_items = [item for item in items if (
                    ('net.if.in[' in item['key_'] or 'net.if.out[' in item['key_']) and (
                    ',errors' in item['key_'] or ',dropped' in item['key_']))]

            errors_total = 0
            dropped_total = 0

            for item in error_items:
                if item.get('lastvalue') is not None:
                    try:
                        value = float(item['lastvalue'])
                        if 'errors' in item['key_']:
                            errors_total += value
                        elif 'dropped' in item['key_']:
                            dropped_total += value
                    except (ValueError, TypeError):
                        continue

            if errors_total > 0 or dropped_total > 0:
                report['network_errors'] = f"Errors: {int(errors_total)}, Dropped: {int(dropped_total)}"
            else:
                report['network_errors'] = "Không có lỗi"

            return report

        except Exception as e:
            logger.error(f"Loi khi lay bao cao cho host {host_id}: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return {}

    def get_all_reports(self) -> List[Dict]:
        reports = []

        try:
            hosts = self.get_all_hosts()

            for host_id in hosts.keys():
                try:
                    report = self.get_host_report(host_id)
                    if report:
                        reports.append(report)
                    time.sleep(0.1)
                except Exception as e:
                    logger.error(f"Loi host {host_id}: {e}")
                    continue

            return reports

        except Exception as e:
            logger.error(f"Loi get_all_reports: {e}")
            return []

    def get_host_summary(self, host_id: str) -> Dict[str, Any]:
        try:
            if not self.connected:
                self.connect()

            # Lấy thông tin host trực tiếp
            hosts = self.get_all_hosts()
            host_info = hosts.get(host_id)

            if not host_info:
                return {}

            report = self.get_host_report(host_id)
            if not report:
                return {}

            summary = {
                'hostname': report.get('hostname', 'Unknown'),
                'cpu_total_usage': report.get('cpu_total_usage', 'N/A'),
                'cpu_cores': report.get('cpu_cores', []),
                'load_average': report.get('load_average', 'N/A'),
                'ram_used': report.get('ram_used', 'N/A'),
                'ram_total': report.get('ram_total', 'N/A'),
                'ram_free': report.get('ram_free', 'N/A'),
                'ram_available': report.get('ram_available', 'N/A'),
                'disks': report.get('disks', []),
                'swap': report.get('swap', 'N/A'),
                'os_type': report.get('os_type', 'unknown')
            }

            if summary['disks']:
                disk_summary = []
                for disk in summary['disks']:
                    disk_summary.append({
                        'filesystem': disk.get('filesystem', 'N/A'),
                        'used': disk.get('used', 'N/A'),
                        'total': disk.get('total', 'N/A'),
                        'free': disk.get('free', 'N/A'),
                        'usage': disk.get('pused', 'N/A')
                    })
                summary['disk_summary'] = disk_summary

            return summary

        except Exception as e:
            logger.error(f"Loi khi lay summary cho host {host_id}: {e}")
            return {}

    def get_all_summaries(self) -> List[Dict]:
        summaries = []

        try:
            hosts = self.get_all_hosts()

            for host_id in hosts.keys():
                try:
                    summary = self.get_host_summary(host_id)
                    if summary:
                        summaries.append(summary)
                    time.sleep(0.05)
                except Exception as e:
                    logger.error(f"Loi host {host_id}: {e}")
                    continue

            return summaries

        except Exception as e:
            logger.error(f"Loi get_all_summaries: {e}")
            return []

    def get_summaries_by_group(self, group_name: str) -> List[Dict]:
        """Lay summaries cua cac hosts trong group"""
        summaries = []

        try:
            hosts = self.get_hosts_by_group(group_name)

            if not hosts:
                logger.warning(f"Khong co hosts nao trong group: {group_name}")
                return summaries

            for host_id in hosts.keys():
                try:
                    summary = self.get_host_summary(host_id)
                    if summary:
                        summaries.append(summary)
                    time.sleep(0.05)
                except Exception as e:
                    logger.error(f"Loi host {host_id}: {e}")
                    continue

            logger.info(f"Da lay {len(summaries)} summaries tu group '{group_name}'")
            return summaries

        except Exception as e:
            logger.error(f"Loi get_summaries_by_group: {e}")
            return []

import requests
import logging
import threading
import time
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, List, Set

logger = logging.getLogger(__name__)


class TelegramHandler:

    def __init__(self, bot_token: str, default_chat_id: str = None, group_chat_id: str = None):
        self.bot_token = bot_token
        self.default_chat_id = default_chat_id
        self.group_chat_id = group_chat_id
        self.base_url = f"https://api.telegram.org/bot{bot_token}"

        self.command_handlers = {}
        self.last_update_id = 0
        self.running = False
        self.thread = None
        self.active_users: Set[str] = set()

        # Vietnam timezone
        self.vn_tz = timezone(timedelta(hours=7))

    def get_vn_time(self, format_str='%Y-%m-%d %H:%M:%S'):
        """Get current time in Vietnam timezone"""
        return datetime.now(self.vn_tz).strftime(format_str)

    def add_active_user(self, chat_id: str):
        self.active_users.add(chat_id)
        logger.info(f"Da them user {chat_id} vao danh sach active. Tong: {len(self.active_users)} users")

    def get_active_users(self) -> List[str]:
        return list(self.active_users)

    def send_message(self, message: str, chat_id: Optional[str] = None, parse_mode: str = "HTML") -> bool:
        try:
            if chat_id is None:
                logger.warning("Khong co chat_id de gui tin nhan")
                return False

            url = f"{self.base_url}/sendMessage"
            payload = {
                "chat_id": chat_id,
                "text": message,
                "parse_mode": parse_mode
            }

            response = requests.post(url, json=payload, timeout=10)
            response.raise_for_status()

            logger.info(f"Da gui tin nhan toi chat_id: {chat_id}")
            return True

        except requests.exceptions.RequestException as e:
            logger.error(f"Loi khi gui tin nhan Telegram toi {chat_id}: {e}")
            return False

    def broadcast_to_active_users(self, message: str) -> int:
        """Gửi tin nhắn tới tất cả người dùng active"""
        success_count = 0

        if not self.active_users:
            logger.warning("Khong co nguoi dung nao trong danh sach active")
            return 0

        logger.info(f"Dang broadcast toi {len(self.active_users)} users...")

        for chat_id in self.active_users:
            if self.send_message(message, chat_id):
                success_count += 1
            time.sleep(0.1)

        logger.info(f"Da gui broadcast thanh cong toi {success_count}/{len(self.active_users)} users")
        return success_count

    def send_to_group(self, message: str) -> bool:
        """Gửi tin nhắn tới nhóm đã cấu hình"""
        if not self.group_chat_id:
            logger.warning("Khong co group_chat_id de gui tin nhan")
            return False

        return self.send_message(message, self.group_chat_id)

    def send_alert(self, alerts: List[Dict]) -> bool:
        """Gui canh bao vuot nguong - CHỈ GỬI ĐẾN NHÓM"""
        try:
            if not alerts:
                logger.info("Khong co canh bao nao de gui")
                return False

            # Nhom canh bao theo host
            alerts_by_host = {}
            for alert in alerts:
                hostname = alert['hostname']
                if hostname not in alerts_by_host:
                    alerts_by_host[hostname] = {
                        'cpu': [],
                        'ram': [],
                        'disk': [],
                        'process': []
                    }

                alert_type = alert['type']
                if alert_type == 'CPU':
                    alerts_by_host[hostname]['cpu'].append(alert)
                elif alert_type == 'RAM':
                    alerts_by_host[hostname]['ram'].append(alert)
                elif alert_type == 'DISK':
                    alerts_by_host[hostname]['disk'].append(alert)
                elif alert_type == 'PROCESS':
                    alerts_by_host[hostname]['process'].append(alert)

            # Tao message
            message = "<b>⚠️ CẢNH BÁO VƯỢT NGƯỠNG</b>\n"
            message += f"<b>Thời gian:</b> {self.get_vn_time('%Y-%m-%d %H:%M:%S')}\n"
            message += "═══════════════════════════════\n\n"

            for hostname, host_alerts in list(alerts_by_host.items())[:10]:
                message += f"<b>🖥 {hostname}</b>\n"

                # CPU
                if host_alerts['cpu']:
                    cpu_value = host_alerts['cpu'][0]['value']
                    message += f"<b>CPU:</b> {cpu_value}\n\n"

                # RAM
                if host_alerts['ram']:
                    message += "<b>RAM:</b>\n"
                    ram_value = host_alerts['ram'][0]['value']
                    message += f"   RAM Usage: {ram_value}\n\n"

                # DISK
                if host_alerts['disk']:
                    message += f"<b>DISK (Total - {len(host_alerts['disk'])}):</b>\n"
                    for alert in host_alerts['disk']:
                        fs_name = alert.get('filesystem', 'Unknown')
                        disk_used = alert.get('disk_used', 'N/A')
                        disk_total = alert.get('disk_total', 'N/A')
                        message += f"   <b>{fs_name}</b> {disk_used}/{disk_total}\n"
                    message += "\n"

                # PROCESS
                if host_alerts['process']:
                    message += "<b>PROCESS:</b>\n"
                    for alert in host_alerts['process'][:5]:
                        process_name = alert.get('process_name', 'Unknown')
                        if len(process_name) > 25:
                            process_name = process_name[:22] + "..."
                        resource = "CPU" if "CPU" in alert['problem'] else "Memory"
                        message += f"   Process {resource} > 80%: {process_name}\n"
                    if len(host_alerts['process']) > 5:
                        message += f"   ...va {len(host_alerts['process']) - 5} processes khac\n"
                    message += "\n"

                message += "\n"

            message += "═══════════════════════════════\n"
            message += f"<b>Tổng:</b> {len(alerts)} cảnh báo từ {len(alerts_by_host)} servers"

            # CHỈ GỬI ĐẾN NHÓM
            if self.group_chat_id:
                result = self.send_to_group(message)
                if result:
                    logger.info(f"✅ Da gui canh bao den group chat: {self.group_chat_id}")
                return result
            else:
                logger.warning("⚠️ Khong co group_chat_id de gui canh bao")
                return False

        except Exception as e:
            logger.error(f"❌ Loi khi gui canh bao: {e}")
            return False

    def send_daily_report(self, reports: List[Dict]) -> bool:
        """Gui bao cao hang ngay - CHỈ GỬI ĐẾN NHÓM"""
        try:
            if not reports:
                logger.warning("Khong co du lieu de tao bao cao")
                return False

            if not self.group_chat_id:
                logger.warning("⚠️ Khong co group_chat_id de gui bao cao")
                return False

            success_count = 0

            for report in reports:
                hostname = report.get('hostname', 'Unknown')

                message = "<b>📊 BÁO CÁO HẰNG NGÀY</b>\n"
                message += f"<b>Server:</b> {hostname}\n"
                message += f"<b>Ngày:</b> {self.get_vn_time('%Y-%m-%d')}\n"
                message += f"<b>Thời gian:</b> {self.get_vn_time('%H:%M:%S')}\n"
                message += "═════════════════════\n"

                # CPU
                cpu_total = report.get('cpu_total_usage', 'N/A')
                message += f"<b>CPU:</b> {cpu_total}\n"

                cpu_cores = report.get('cpu_cores', [])
                if cpu_cores:
                    for core in cpu_cores[:8]:
                        message += f"   Core {core['core']}: {core['usage']}\n"
                    if len(cpu_cores) > 8:
                        message += f"   ...va {len(cpu_cores) - 8} cores khac\n"

                load_avg = report.get('load_average', 'N/A')
                message += f"<b>Load average:</b> {load_avg}\n"

                cpu_count = report.get('cpu_count', 'N/A')
                message += f"<b>Total cores/threads:</b> {cpu_count}\n\n"

                # RAM
                message += "<b>RAM:</b>\n"
                ram_total = report.get('ram_total', 'N/A')
                ram_used = report.get('ram_used', 'N/A')
                ram_free = report.get('ram_free', 'N/A')
                swap = report.get('swap', 'N/A')

                message += f"   <b>Total:</b> {ram_total}\n"
                message += f"   <b>Used:</b> {ram_used}\n"
                message += f"   <b>Free:</b> {ram_free}\n"
                if swap and swap != "Khong" and swap != "N/A":
                    message += f"   <b>Swap:</b> {swap}\n"
                else:
                    message += f"   <b>Swap:</b> Không\n"
                message += "\n"

                # DISK
                message += "<b>DISK:</b>\n"
                disks = report.get('disks', [])
                if disks:
                    for disk in disks:
                        fs = disk.get('filesystem', '/')
                        total = disk.get('total', 'N/A')
                        used = disk.get('used', 'N/A')
                        free = disk.get('free', 'N/A')

                        message += f"   <b>Disk {fs}</b>\n"
                        message += f"      <b>Total:</b> {total}\n"
                        message += f"      <b>Used:</b> {used}\n"
                        message += f"      <b>Free:</b> {free}\n"

                    disk_io = report.get('disk_io', 'N/A')
                    if disk_io != 'N/A':
                        message += f"   <b>Disk I/O:</b> {disk_io}\n"
                else:
                    message += "   Không có dữ liệu\n"
                message += "\n"

                # NETWORK
                bandwidth = report.get('network_bandwidth', 'N/A')
                errors = report.get('network_errors', 'Không có lỗi')

                message += f"<b>Bandwidth I/O:</b> {bandwidth}\n"
                message += f"<b>Package loss/error:</b> {errors}\n"

                # CHỈ GỬI ĐẾN NHÓM
                if self.send_to_group(message):
                    success_count += 1

                time.sleep(1)

            logger.info(f"✅ Da gui {success_count}/{len(reports)} bao cao den group")
            return success_count > 0

        except Exception as e:
            logger.error(f"❌ Loi khi gui bao cao: {e}")
            return False

    def send_check_result(self, summaries: List[Dict], chat_id: str, group_name: str = "all") -> bool:
        """Gui ket qua /performance_check - Chỉ gửi cho người yêu cầu"""
        try:
            if not summaries:
                message = "<b>KẾT QUẢ KIỂM TRA</b>\n"
                if group_name != "all":
                    message += f"<b>Group:</b> {group_name}\n"
                message += f"<b>Thời gian:</b> {self.get_vn_time('%H:%M:%S')}\n"
                message += "═════════════════════\n"
                message += "Không có dữ liệu từ các servers\n"
                return self.send_message(message, chat_id=chat_id)

            # SỬA DỤNG THỜI GIAN VIỆT NAM
            message = "<b>KẾT QUẢ KIỂM TRA</b>\n"
            if group_name != "all":
                message += f"<b>Group:</b> {group_name}\n"
            message += f"<b>Thời gian:</b> {self.get_vn_time('%H:%M:%S')}\n"
            message += "═════════════════════\n"

            for summary in summaries:
                hostname = summary.get('hostname', 'Unknown')
                message += f"<b>{hostname}</b>\n"

                # CPU
                cpu = summary.get('cpu_total_usage', 'N/A')
                message += f"<b>CPU:</b> Percentage usage: {cpu}\n"

                cpu_cores = summary.get('cpu_cores', [])
                if cpu_cores:
                    for core in cpu_cores[:4]:
                        message += f"   Core {core['core']}: {core['usage']}\n"
                    if len(cpu_cores) > 4:
                        message += f"   ...va {len(cpu_cores) - 4} cores khac\n"

                # RAM - HIEN THI DAY DU
                message += "<b>RAM:</b>\n"
                ram_total = summary.get('ram_total', 'N/A')
                ram_used = summary.get('ram_used', 'N/A')
                ram_free = summary.get('ram_free', 'N/A')
                swap = summary.get('swap', 'N/A')

                message += f"   <b>Total:</b> {ram_total}\n"
                message += f"   <b>Used:</b> {ram_used}\n"
                message += f"   <b>Free:</b> {ram_free}\n"
                if swap and swap != "Khong" and swap != "N/A":
                    message += f"   <b>Swap:</b> {swap}\n"
                else:
                    message += f"   <b>Swap:</b> Không\n"

                # DISK - HIEN THI: Disk name: Used/Total
                disks = summary.get('disks', [])
                if disks:
                    message += f"<b>DISK (Total - {len(disks)}):</b>\n"
                    for disk in disks:
                        fs = disk.get('filesystem', '/')
                        used = disk.get('used', 'N/A')
                        total = disk.get('total', 'N/A')

                        # Format: Disk name: Used/Total
                        message += f"   <b>Disk {fs}</b> {used}/{total}\n"
                else:
                    message += f"<b>DISK:</b> Không có dữ liệu\n"

                message += "═════════════════════\n"

            message += f"<b>Tông cộng:</b> {len(summaries)} servers"

            # Chỉ gửi cho người yêu cầu
            return self.send_message(message, chat_id=chat_id)

        except Exception as e:
            logger.error(f"Loi khi gui ket qua check: {e}")
            return False

    def register_command(self, command: str, handler):
        self.command_handlers[command] = handler

    def start_polling(self, poll_interval: int = 1):
        self.running = True
        self.thread = threading.Thread(target=self._poll_updates, args=(poll_interval,))
        self.thread.daemon = True
        self.thread.start()
        logger.info("Da bat dau lang nghe Telegram commands")

    def stop_polling(self):
        self.running = False
        if self.thread:
            self.thread.join(timeout=5)
        logger.info("Da dung lang nghe Telegram commands")

    def _poll_updates(self, poll_interval: int):
        while self.running:
            try:
                updates = self.get_updates()
                for update in updates:
                    self._process_update(update)
                time.sleep(poll_interval)
            except Exception as e:
                logger.error(f"Loi khi poll updates: {e}")
                time.sleep(5)

    def get_updates(self) -> List[Dict]:
        try:
            url = f"{self.base_url}/getUpdates"
            params = {
                "offset": self.last_update_id + 1,
                "timeout": 30,
                "allowed_updates": ["message"]
            }

            response = requests.get(url, params=params, timeout=35)
            response.raise_for_status()

            data = response.json()
            if data.get("ok") and "result" in data:
                updates = data["result"]
                if updates:
                    self.last_update_id = max(update["update_id"] for update in updates)
                return updates
            return []

        except requests.exceptions.RequestException as e:
            logger.error(f"Loi khi lay updates: {e}")
            return []

    def _process_update(self, update: Dict):
        try:
            if "message" not in update:
                return

            message = update["message"]
            chat_id = str(message["chat"]["id"])

            self.add_active_user(chat_id)

            if "text" not in message:
                return

            text = message["text"].strip()

            if text.startswith("/"):
                parts = text.split()
                command = parts[0].lower()

                if command in self.command_handlers:
                    handler = self.command_handlers[command]
                    if callable(handler):
                        thread = threading.Thread(
                            target=self._handle_command,
                            args=(handler, command, chat_id, parts[1:] if len(parts) > 1 else [])
                        )
                        thread.daemon = True
                        thread.start()

        except Exception as e:
            logger.error(f"Loi khi xu ly update: {e}")

    def _handle_command(self, handler, command: str, chat_id: str, args: List[str]):
        try:
            logger.info(f"Xu ly command: {command} tu chat_id: {chat_id}")

            response = handler(args, chat_id)

            if response:
                self.send_message(response, chat_id=chat_id)

        except Exception as e:
            logger.error(f"Loi khi xu ly command {command}: {e}")
            self.send_message(f"Loi khi xu ly lenh: {str(e)}", chat_id=chat_id)
import logging
import time
import schedule
import pytz

from config import *
from datetime import datetime, timedelta
from telegram_handler import TelegramHandler
from zabbix_handler import ZabbixHandler

# Configure logging
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL),
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


class SystemMonitor:
    def __init__(self):
        self.telegram = TelegramHandler(
            bot_token=TELEGRAM_BOT_TOKEN,
            default_chat_id=None,
            group_chat_id=GROUP_CHAT_ID
        )
        self.zabbix = ZabbixHandler(ZABBIX_SERVER, ZABBIX_USER, ZABBIX_PASSWORD)
        self.threshold = THRESHOLD

        # Track last alert time to prevent duplicates
        self.last_alert_hosts = {}
        self.alert_cooldown = 300

        # Vietnam timezone
        self.vn_tz = pytz.timezone('Asia/Ho_Chi_Minh')

        # Đăng ký commands
        self._register_commands()

    def _register_commands(self):
        """Đăng ký command /performance_check, /performance_start, và /performance_groups"""
        self.telegram.register_command("/performance_check", self._handle_check)
        self.telegram.register_command("/performance_start", self._handle_start)
        self.telegram.register_command("/performance_groups", self._handle_groups)

    def _handle_start(self, args, chat_id) -> str:
        """Xử lý lệnh /performance_start"""
        logger.info(f"User {chat_id} đã kích hoạt bot")
        return (
            "<b>Zabbix Monitor Bot</b>\n\n"
            "<b>Các lệnh có sẵn:</b>\n"
            "/performance_check all - Kiểm tra tất cả servers\n"
            "/performance_check &lt;group_name&gt; - Kiểm tra servers trong group\n"
            "/performance_groups - Xem danh sách các groups\n"
            "/performance_start - Hiển thị menu này\n\n"
            "<b>THÔNG BÁO NHÓM:</b>\n"
            f"• Cảnh báo tự động sẽ được gửi lên nhóm\n"
            f"• Báo cáo hằng ngày lúc {REPORT_TIME} sẽ gửi đến nhóm\n"
            f"• Kiểm tra tự động mỗi {CHECK_INTERVAL} phút\n\n"
            f"<b>Khi RAM, CPU vượt ngưỡng:</b> {THRESHOLD}% thì sẽ tự động gửi cảnh báo\n"
        )

    def _handle_groups(self, args, chat_id) -> str:
        """Xử lý lệnh /performance_groups - Hiển thị danh sách groups"""
        try:
            logger.info(f"Dang xu ly lenh /performance_groups tu chat_id: {chat_id}")

            if not self.zabbix.connect():
                return "❌ Khong the ket noi toi Zabbix server"

            groups = self.zabbix.get_all_host_groups()

            if not groups:
                return "❌ Khong tim thay groups nao"

            message = "<b>DANH SÁCH HOST GROUPS</b>\n"
            message += f"<b>Thời gian:</b> {self.zabbix.get_vn_time('%H:%M:%S')}\n"
            message += "═════════════════════\n"

            sorted_groups = sorted(groups.items(), key=lambda x: x[0])

            for group_name, group_info in sorted_groups:
                hosts = group_info.get('hosts', [])
                host_count = len(hosts)

                message += f"📁 <b>{group_name}</b> ({host_count} hosts)\n"

                if hosts:
                    host_names = [h.get('name', h.get('host', 'Unknown')) for h in hosts[:5]]
                    message += f"       • {', '.join(host_names)}"
                    if host_count > 5:
                        message += f"       • ...va {host_count - 5} hosts khac\n"
                message += "\n"

            message += "═════════════════════\n"
            message += f"<b>Tổng cộng:</b> {len(groups)} groups\n\n"
            message += "<i>Sử dụng: /performance_check &lt;group_name&gt; để kiểm tra group cụ thể</i>"

            return message

        except Exception as e:
            logger.error(f"Loi khi xu ly /performance_groups: {e}")
            return f"❌ Loi: {str(e)}"

    def _handle_check(self, args, chat_id) -> str:
        """Xử lý lệnh /performance_check [all|group_name]"""
        try:
            if not args:
                return (
                    "❌ <b>Cách sử dụng:</b>\n"
                    "/performance_check all - Kiểm tra tất cả servers\n"
                    "/performance_check &lt;group_name&gt; - Kiểm tra servers trong group\n\n"
                    "Vi du: /performance_check Linux Servers\n"
                    "Su dung /performance_groups để xem danh sách groups"
                )

            group_name = " ".join(args).strip()
            logger.info(f"Dang xu ly lenh /performance_check '{group_name}' tu chat_id: {chat_id}...")

            if not self.zabbix.connect():
                return "❌ Khong the ket noi toi Zabbix server"

            if group_name.lower() == "all":
                summaries = self.zabbix.get_all_summaries()
                display_group = "all"
            else:
                groups = self.zabbix.get_all_host_groups()
                matched_group = None

                for gname in groups.keys():
                    if gname.lower() == group_name.lower():
                        matched_group = gname
                        break

                if not matched_group:
                    for gname in groups.keys():
                        if group_name.lower() in gname.lower():
                            matched_group = gname
                            break

                if not matched_group:
                    available_groups = "\n".join([f"   • {g}" for g in list(groups.keys())[:10]])
                    return (
                        f"❌ Không tìm thấy group: <b>{group_name}</b>\n\n"
                        f"<b>Các groups có sẵn:</b>\n{available_groups}\n\n"
                        "Sử dụng /performance_groups để xem danh sách đầy đủ"
                    )

                summaries = self.zabbix.get_summaries_by_group(matched_group)
                display_group = matched_group

            if not summaries:
                return f"❌ Khong tim thay hosts nao trong group: <b>{display_group}</b>"

            self.telegram.send_check_result(summaries, chat_id, display_group)
            return None

        except Exception as e:
            logger.error(f"Loi khi xu ly /performance_check: {e}")
            return f"❌ Loi: {str(e)}"

    def _should_send_alert(self, hostname: str, alert_type: str, alert_value: str) -> bool:
        """Check if alert should be sent based on cooldown period"""
        current_time = time.time()
        alert_key = f"{alert_type}_{alert_value}"

        if hostname not in self.last_alert_hosts:
            self.last_alert_hosts[hostname] = {}

        if alert_key not in self.last_alert_hosts[hostname]:
            self.last_alert_hosts[hostname][alert_key] = current_time
            logger.info(f"New alert: {hostname} - {alert_key}")
            return True

        last_alert_time = self.last_alert_hosts[hostname][alert_key]
        time_since_last = current_time - last_alert_time

        if time_since_last >= self.alert_cooldown:
            self.last_alert_hosts[hostname][alert_key] = current_time
            logger.info(f"Alert cooldown expired ({time_since_last:.0f}s): {hostname} - {alert_key}")
            return True

        logger.info(f"Alert in cooldown ({time_since_last:.0f}s remaining): {hostname} - {alert_key}")
        return False

    def check_threshold_and_alert(self):
        """Kiểm tra ngưỡng và gửi cảnh báo"""
        try:
            logger.info(f"Dang kiem tra nguong {self.threshold}%...")

            logger.info("Reconnecting to Zabbix for fresh data...")
            self.zabbix.disconnect()

            if not self.zabbix.connect():
                logger.error("Khong the ket noi toi Zabbix")
                return

            alerts = self.zabbix.get_all_alerts(self.threshold)

            if alerts:
                filtered_alerts = []
                for alert in alerts:
                    hostname = alert['hostname']
                    alert_type = alert['type']
                    alert_value = alert['value']

                    if alert_type == 'PROCESS':
                        process_name = alert.get('process_name', '')
                        alert_type = f"{alert_type}_{process_name}"

                    if self._should_send_alert(hostname, alert_type, alert_value):
                        filtered_alerts.append(alert)

                if not filtered_alerts:
                    logger.info(f"Tat ca {len(alerts)} canh bao deu trong cooldown period")
                    return

                logger.info(f"Phat hien {len(filtered_alerts)} canh bao moi vuot nguong {self.threshold}%")

                cpu_alerts = [a for a in filtered_alerts if a['type'] == 'CPU']
                ram_alerts = [a for a in filtered_alerts if a['type'] == 'RAM']
                disk_alerts = [a for a in filtered_alerts if a['type'] == 'DISK']
                process_alerts = [a for a in filtered_alerts if a['type'] == 'PROCESS']

                logger.info(f"  • CPU alerts: {len(cpu_alerts)}")
                logger.info(f"  • RAM alerts: {len(ram_alerts)}")
                logger.info(f"  • Disk alerts: {len(disk_alerts)}")
                logger.info(f"  • Process alerts: {len(process_alerts)}")

                sent = self.telegram.send_alert(filtered_alerts)

                if sent:
                    if GROUP_CHAT_ID:
                        logger.info(f"Da gui canh bao den nhom {GROUP_CHAT_ID}")
                else:
                    logger.warning("Khong gui duoc canh bao")
            else:
                logger.info(f"Khong co canh bao nao vuot nguong {self.threshold}%")

        except Exception as e:
            logger.error(f"Loi khi kiem tra nguong: {e}")

    def send_daily_report(self):
        """Gửi báo cáo hàng ngày"""
        try:
            # Log thời gian hiện tại
            now_vn = datetime.now(self.vn_tz)
            logger.info(f"=" * 60)
            logger.info(f"BAO CAO HANG NGAY DUOCKICH HOAT")
            logger.info(f"Thoi gian hien tai (VN): {now_vn.strftime('%Y-%m-%d %H:%M:%S')}")
            logger.info(f"=" * 60)

            logger.info("Reconnecting to Zabbix for fresh data...")
            self.zabbix.disconnect()

            if not self.zabbix.connect():
                logger.error("Khong the ket noi toi Zabbix")
                return

            reports = self.zabbix.get_all_reports()

            if reports:
                logger.info(f"Dang gui bao cao hang ngay den nhom: {GROUP_CHAT_ID}")
                sent = self.telegram.send_daily_report(reports)

                if sent:
                    logger.info(f"✅ Da gui bao cao hang ngay thanh cong")
                    logger.info(f"Tong so servers: {len(reports)}")

                    for report in reports:
                        hostname = report.get('hostname', 'Unknown')
                        disks = report.get('disks', [])
                        logger.info(f"  • {hostname}: {len(disks)} disks")
                else:
                    logger.warning("❌ Khong gui duoc bao cao hang ngay")
            else:
                logger.warning("Khong co du lieu de tao bao cao")

        except Exception as e:
            logger.error(f"Loi khi gui bao cao hang ngay: {e}")

    def _get_schedule_time_in_server_timezone(self):
        """
        Tính toán thời gian schedule dựa trên timezone của máy chủ
        Returns: (schedule_time_str, log_message)
        """
        # Parse REPORT_TIME (VN time)
        vn_hour, vn_minute = map(int, REPORT_TIME.split(':'))

        # Tạo datetime object cho thời gian VN
        now_vn = datetime.now(self.vn_tz)
        report_time_vn = now_vn.replace(hour=vn_hour, minute=vn_minute, second=0, microsecond=0)

        # Lấy timezone của máy chủ
        server_tz = datetime.now().astimezone().tzinfo

        # Chuyển đổi sang timezone của máy chủ
        report_time_server = report_time_vn.astimezone(server_tz)

        schedule_time = f"{report_time_server.hour:02d}:{report_time_server.minute:02d}"

        log_msg = (
            f"Schedule daily report:\n"
            f"  • VN time: {REPORT_TIME}\n"
            f"  • Server timezone: {server_tz}\n"
            f"  • Server time: {schedule_time}\n"
            f"  • Current VN time: {now_vn.strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"  • Current server time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
        )

        return schedule_time, log_msg

    def run(self):
        """Chạy monitoring system"""
        logger.info("=" * 80)
        logger.info("KHOI DONG HE THONG GIAM SAT")
        logger.info("=" * 80)
        logger.info(f"Nguong canh bao: {self.threshold}%")
        logger.info(f"Bao cao hang ngay: {REPORT_TIME} (VN)")
        logger.info(f"Kiem tra tu dong: moi {CHECK_INTERVAL} phut")
        logger.info(f"Group chat ID: {GROUP_CHAT_ID}")

        if not self.zabbix.connect():
            logger.error("❌ Khong the ket noi toi Zabbix. Vui long kiem tra cau hinh.")
            return

        # Bắt đầu lắng nghe Telegram commands
        self.telegram.start_polling()

        # Schedule báo cáo hằng ngày với timezone đúng
        schedule_time, log_msg = self._get_schedule_time_in_server_timezone()
        logger.info(log_msg)

        schedule.every().day.at(schedule_time).do(self.send_daily_report)

        # Schedule kiểm tra ngưỡng tự động
        schedule.every(CHECK_INTERVAL).minutes.do(self.check_threshold_and_alert)

        # Chạy kiểm tra ngay lập tức
        self.check_threshold_and_alert()

        logger.info("=" * 80)
        logger.info("HE THONG DA SAN SANG")
        logger.info("=" * 80)

        # Main loop
        while True:
            try:
                schedule.run_pending()
                time.sleep(60)
            except KeyboardInterrupt:
                logger.info("🛑 Dang dung he thong...")
                self.telegram.stop_polling()
                self.zabbix.disconnect()
                break
            except Exception as e:
                logger.error(f"❌ Loi trong main loop: {e}")
                time.sleep(60)


def main():
    monitor = SystemMonitor()
    monitor.run()


if __name__ == "__main__":
    main()
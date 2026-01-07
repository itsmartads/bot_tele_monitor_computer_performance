import os
from dotenv import load_dotenv

load_dotenv()

# Telegram Configuration
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
GROUP_CHAT_ID = os.getenv("GROUP_CHAT_ID", "")

# Zabbix Configuration
ZABBIX_SERVER = os.getenv("ZABBIX_SERVER", "")
ZABBIX_USER = os.getenv("ZABBIX_USER", "")
ZABBIX_PASSWORD = os.getenv("ZABBIX_PASSWORD", "")

# Application Settings
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
ALERT_MIN_SEVERITY = int(os.getenv("ALERT_MIN_SEVERITY", "3"))
REPORT_TIME = os.getenv("REPORT_TIME", "10:00")
THRESHOLD = int(os.getenv("THRESHOLD", "80"))
CHECK_INTERVAL = int(os.getenv("CHECK_INTERVAL", "1"))

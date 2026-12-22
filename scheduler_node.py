import time
import schedule
from backup_local_ledger import secure_tripoli_backup

def job():
    print("[*] بدء عملية النسخ الاحتياطي التلقائي المجدولة لعقدة طرابلس...")
    secure_tripoli_backup()

# جدولة النسخ الاحتياطي ليتم تنفيذه تلقائياً كل 24 ساعة (أو حسب رغبتك)
schedule.every().day.at("02:00").do(job)

print("[+] نظام الجدولة التلقائية لعقدة طرابلس يعمل الآن في الخلفية...")
print("[*] سيتم أخذ نسخة احتياطية يومياً الساعة 02:00 صباحاً بالتوقيت المحلي.")

while True:
    schedule.run_pending()
    time.sleep(60)
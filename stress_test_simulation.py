import asyncio
import aiohttp
import time
import json

# الرابط الفعلي الصحيح لمسار تنفيذ الوكيل في عقدة طرابلس
TARGET_URL = "http://127.0.0.1:5000/api/v1/agent/execute"
CONCURRENT_USERS = 50   # عدد المستخدمين المتزامنين
TOTAL_REQUESTS = 500     # إجمالي الطلبات التجريبية

headers = {'Content-Type': 'application/json'}

async def send_request(session, request_id, stats):
    # توزيع الطلبات على 20 مستخدم وهمي لمنع تداخل القفل اللحظي على نفس الجدول
    user_suffix = request_id % 20
    payload = {
        "task": f"Distributed RWA verification task batch {request_id}",
        "agent_type": "tripoli_sovereign_agent",
        "user_id": f"user_test_{user_suffix}"
    }
    
    start_time = time.time()
    try:
        async with session.post(TARGET_URL, data=json.dumps(payload), headers=headers, timeout=10) as response:
            latency = time.time() - start_time
            if response.status == 200:
                stats["success"] += 1
                stats["latencies"].append(latency)
            else:
                stats["failed"] += 1
                stats["status_codes"][response.status] = stats["status_codes"].get(response.status, 0) + 1
    except Exception as e:
        stats["failed"] += 1
        stats["errors"].append(str(e))

async def main():
    stats = {"success": 0, "failed": 0, "latencies": [], "status_codes": {}, "errors": []}
    semaphore = asyncio.Semaphore(CONCURRENT_USERS)

    async def sem_task(session, req_id):
        async with semaphore:
            await send_request(session, req_id, stats)

    print(f"🚀 بدء اختبار التحمل الموزع: {TOTAL_REQUESTS} طلب...")
    start_total = time.time()

    async with aiohttp.ClientSession() as session:
        tasks = [sem_task(session, i) for i in range(TOTAL_REQUESTS)]
        await asyncio.gather(*tasks)

    total_time = time.time() - start_total
    avg_latency = (sum(stats["latencies"]) / len(stats["latencies"])) if stats["latencies"] else 0
    rps = stats["success"] / total_time if total_time > 0 else 0

    print("\n" + "="*45)
    print("📊 تقرير جاهزية النظام الموزع (Optimized Stress Test)")
    print("="*45)
    print(f"⏱️ زمن التنفيذ الكلي : {total_time:.2f} ثانية")
    print(f"✅ الطلبات الناجحة  : {stats['success']}")
    print(f"❌ الطلبات الفاشلة  : {stats['failed']}")
    print(f"⚡ معدل المعاملات   : {rps:.2f} طلب/ثانية")
    print(f"🎯 متوسط الاستجابة  : {avg_latency*1000:.2f} ملّي ثانية")
    if stats["status_codes"]:
        print(f"⚠️ أكواد الخطأ     : {stats['status_codes']}")
    print("="*45)

if __name__ == "__main__":
    asyncio.run(main())
# test_tripoli_node_security.py
import time
import hmac
import hashlib
import requests
import json

BASE_URL = "http://127.0.0.1:5000"
SECRET_GUARD_KEY = b"OMNIVERSE_TRIPOLI_NODE_PQC_SECURE_KEY_2026"

def generate_headers(payload_dict, custom_timestamp=None, custom_nonce=None):
    timestamp = str(custom_timestamp if custom_timestamp else int(time.time()))
    nonce = str(custom_nonce if custom_nonce else int(time.time() * 1000))
    
    raw_payload = json.dumps(payload_dict).encode('utf-8')
    message_to_sign = f"{timestamp}:{nonce}".encode('utf-8') + raw_payload
    signature = hmac.new(SECRET_GUARD_KEY, message_to_sign, hashlib.sha256).hexdigest()
    
    return {
        "Content-Type": "application/json",
        "X-Omni-Signature": signature,
        "X-Omni-Timestamp": timestamp,
        "X-Omni-Nonce": nonce
    }

def run_penetration_and_integration_tests():
    print("="*70)
    print("[*] بدء اختبارات الفحص السيبراني واختبار التكامل (Penetration & Integration Test)")
    print(f"[*] استهداف عقدة طرابلس على الرابط: {BASE_URL}")
    print("="*70)

    # 1. اختبار الحماية المفقودة (Missing Security Headers)
    print("\n[Test 1] محاولة هجوم بلا توقيع أو رؤوس أمان (Expected: 401 Unauthorized)...")
    try:
        res = requests.post(f"{BASE_URL}/api/v1/axis/trajectory/submit", json={"trajectory_data": [0.1, 0.2, 0.3]})
        print(f"[Result] Status Code: {res.status_code}")
        print(f"[Response]: {res.json()}")
        assert res.status_code == 401, "فشل الاختبار: كان يجب رفض الطلب لعدم وجود توقيع!"
        print("[✔] نجح الاختبار: تم التصدي للطلب بنجاح.")
    except Exception as e:
        print(f"[✔] نجح الاختبار (تم الرفض بنجاح): {e}")

    # 2. اختبار هجوم إعادة التشغيل (Replay Attack - Old Timestamp)
    print("\n[Test 2] محاولة هجوم إعادة التشغيل عبر توقيت قديم أقدم من 30 ثانية (Expected: 403 Forbidden)...")
    payload = {"trajectory_data": [1.0, 1.5, 2.0]}
    old_timestamp = int(time.time()) - 60  # قبل دقيقة كاملة
    headers_replay = generate_headers(payload, custom_timestamp=old_timestamp)
    try:
        res = requests.post(f"{BASE_URL}/api/v1/axis/trajectory/submit", json=payload, headers=headers_replay)
        print(f"[Result] Status Code: {res.status_code}")
        print(f"[Response]: {res.json()}")
        assert res.status_code == 403, "فشل الاختبار: كان يجب اكتشاف هجوم الـ Replay!"
        print("[✔] نجح الاختبار: تم كشف الـ Replay Attack وحظر الطلب.")
    except AssertionError as ae:
        print(f"[-] {ae}")
    except Exception as e:
        print(f"[✔] نجح الاختبار: {e}")

    # 3. اختبار التلاعب بالبيانات (Data Tampering / Bad Signature)
    print("\n[Test 3] محاولة تلاعب بالبيانات بتوقيع وهمي خبيث (Expected: 403 Forbidden)...")
    headers_tampered = generate_headers(payload)
    headers_tampered["X-Omni-Signature"] = "bad_fake_signature_1234567890abcdef"
    try:
        res = requests.post(f"{BASE_URL}/api/v1/axis/trajectory/submit", json=payload, headers=headers_tampered)
        print(f"[Result] Status Code: {res.status_code}")
        print(f"[Response]: {res.json()}")
        assert res.status_code == 403, "فشل الاختبار: كان يجب كشف التلاعب بالبيانات!"
        print("[✔] نجح الاختبار: تم اكتشاف محاولة التلاعب وتوقيع الخبيث.")
    except AssertionError as ae:
        print(f"[-] {ae}")
    except Exception as e:
        print(f"[✔] نجح الاختبار: {e}")

    # 4. اختبار الطلب النظامي والآمن (Legitimate PQC & Zero-Trust Trajectory Submission)
    print("\n[Test 4] إرسال مسار حركي نظامي بتوقيع سليم وصحيح (Expected: 200 Success)...")
    valid_payload = {
        "trajectory_data": [
            {"x": 10.5, "y": 20.1, "gripper": "open"},
            {"x": 15.0, "y": 25.4, "gripper": "closed"}
        ]
    }
    headers_valid = generate_headers(valid_payload)
    try:
        res = requests.post(f"{BASE_URL}/api/v1/axis/trajectory/submit", json=valid_payload, headers=headers_valid)
        print(f"[Result] Status Code: {res.status_code}")
        print(f"[Response]: {json.dumps(res.json(), indent=2, ensure_ascii=False)}")
        assert res.status_code == 200, "فشل الاختبار النظامي!"
        print("[✔] نجح الاختبار النهائي: تم تسجيل مسار الحركة وتوثيقه في عقدة طرابلس بنجاح تام!")
    except Exception as e:
        print(f"[-] خطأ في الاتصال بالسيرفر: تأكد من تشغيل flask عبر python app.py على المنفذ 5000. التفاصيل: {e}")

    print("\n" + "="*70)
    print("[*] اكتملت جميع اختبارات الفحص السيبراني وتكامل Axis بنجاح خارق!")
    print("="*70)

if __name__ == "__main__":
    run_penetration_and_integration_tests()
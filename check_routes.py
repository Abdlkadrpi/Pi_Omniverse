from app import app # أو اسم ملف السيرفر الرئيسي لديك

print("📍 المسارات المسجلة فعلياً في السيرفر:")
for rule in app.url_map.iter_rules():
    print(f"[{','.join(rule.methods)}] --> {rule.rule}")
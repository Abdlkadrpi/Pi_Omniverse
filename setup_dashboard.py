import os

print("[*] بدء بناء وتحديث لوحة تحكم أومنيفيرس للواجهة الأمامية...")

templates_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")
os.makedirs(templates_dir, exist_ok=True)

index_html_code = '''<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Omniverse Smart City - Tripoli Sovereign Node v0.6.3</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.rtl.min.css" rel="stylesheet">
    <style>
        body { background-color: #0d1117; color: #c9d1d9; font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; }
        .card { background-color: #161b22; border: 1px solid #30363d; border-radius: 10px; margin-bottom: 20px; }
        .card-header { border-bottom: 1px solid #30363d; color: #58a6ff; font-weight: bold; }
        .badge-active { background-color: #238636; color: white; }
        .btn-custom { background-color: #238636; color: white; border: none; }
        .btn-custom:hover { background-color: #2ea043; color: white; }
        pre { background-color: #0d1117; padding: 10px; border-radius: 5px; color: #7ee787; font-size: 0.85rem; }
    </style>
</head>
<body>
    <div class="container py-4">
        <div class="d-flex justify-content-between align-items-center mb-4">
            <h2>🏢 أومنيفيرس - لوحة تحكم عقدة طرابلس السيادية</h2>
            <span class="badge badge-active fs-6">v0.6.3 Active & Secured</span>
        </div>

        <div class="row">
            <!-- حالة العقدة -->
            <div class="col-md-4">
                <div class="card p-3">
                    <div class="card-header mb-2">📡 حالة العقدة والدرع الأمني</div>
                    <p class="mb-1"><strong>العقدة:</strong> Tripoli Node 01</p>
                    <p class="mb-1"><strong>الوقود السيادي:</strong> LYO Token</p>
                    <p class="mb-1"><strong>درع الحماية:</strong> PQC & Zero-Trust Active</p>
                    <button onclick="checkNodeStatus()" class="btn btn-outline-info btn-sm mt-2 w-100">تحديث حالة العقدة</button>
                </div>
            </div>

            <!-- عداد الذكاء الاصطناعي -->
            <div class="col-md-8">
                <div class="card p-3">
                    <div class="card-header mb-2">⚡ عداد استهلاك الذكاء الاصطناعي (LYO Metering)</div>
                    <div class="row g-2">
                        <div class="col-md-5">
                            <input type="text" id="userId" class="form-control form-control-sm bg-dark text-white border-secondary" value="user_abd_01" placeholder="User ID">
                        </div>
                        <div class="col-md-3">
                            <input type="number" id="promptTokens" class="form-control form-control-sm bg-dark text-white border-secondary" value="1000" placeholder="Prompt Tokens">
                        </div>
                        <div class="col-md-3">
                            <input type="number" id="completionTokens" class="form-control form-control-sm bg-dark text-white border-secondary" value="500" placeholder="Completion">
                        </div>
                        <div class="col-md-1">
                            <button onclick="consumeTokens()" class="btn btn-custom btn-sm w-100">خصم</button>
                        </div>
                    </div>
                    <div id="meterResult" class="mt-2"></div>
                </div>
            </div>
        </div>

        <!-- توثيق RWA والسجل الدائم -->
        <div class="row">
            <div class="col-md-5">
                <div class="card p-3">
                    <div class="card-header mb-2">📜 توثيق الأصول السيادية (RWA Notary)</div>
                    <input type="text" id="assetName" class="form-control form-control-sm mb-2 bg-dark text-white border-secondary" value="Tripoli Smart Grid Node" placeholder="اسم الأصل">
                    <input type="number" id="assetValue" class="form-control form-control-sm mb-2 bg-dark text-white border-secondary" value="500" placeholder="القيمة المالية">
                    <button onclick="notarizeRwa()" class="btn btn-primary btn-sm w-100">توثيق الأصل رقمياً</button>
                    <div id="rwaResult" class="mt-2"></div>
                </div>
            </div>

            <div class="col-md-7">
                <div class="card p-3">
                    <div class="card-header d-flex justify-content-between align-items-center mb-2">
                        <span>📊 السجل الدائم للشرائح والمعاملات</span>
                        <button onclick="loadPersistentLedger()" class="btn btn-sm btn-outline-light">تحديث السجل</button>
                    </div>
                    <div id="ledgerContainer" style="max-height: 250px; overflow-y: auto;">
                        <p class="text-muted text-center">اضغط تحديث لعرض المعاملات...</p>
                    </div>
                </div>
            </div>
        </div>
    </div>

    <script>
        async function checkNodeStatus() {
            const res = await fetch('/api/agent/status');
            const data = await res.json();
            alert("حالة العقدة: " + data.status + "\\nالمدير العام: " + data.manager);
        }

        async function consumeTokens() {
            const userId = document.getElementById('userId').value;
            const promptTokens = parseInt(document.getElementById('promptTokens').value);
            const completionTokens = parseInt(document.getElementById('completionTokens').value);

            const res = await fetch('/api/ai/metered-consume', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({user_id: userId, prompt_tokens: promptTokens, completion_tokens: completionTokens})
            });
            const data = await res.json();
            document.getElementById('meterResult').innerHTML = `<pre>${JSON.stringify(data, null, 2)}</pre>`;
            loadPersistentLedger();
        }

        async function notarizeRwa() {
            const assetName = document.getElementById('assetName').value;
            const assetValue = parseFloat(document.getElementById('assetValue').value);

            const res = await fetch('/api/rwa/notarize', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({assetName: assetName, assetValue: assetValue, ownerUid: "user_abd_01", currency: "PI", kycVerified: true})
            });
            const data = await res.json();
            document.getElementById('rwaResult').innerHTML = `<pre>${JSON.stringify(data, null, 2)}</pre>`;
            loadPersistentLedger();
        }

        async function loadPersistentLedger() {
            const res = await fetch('/api/agent/persistent-ledger');
            const data = await res.json();
            let html = '<table class="table table-dark table-striped table-sm fs-7"><thead><tr><th>Payment ID</th><th>المستخدم</th><th>المبلغ</th><th>العملة</th><th>الحالة</th></tr></thead><tbody>';
            if(data.records && data.records.length > 0) {
                data.records.forEach(r => {
                    html += `<tr><td>${r.paymentId}</td><td>${r.userUid}</td><td>${r.amount}</td><td><span class="badge bg-primary">${r.currency}</span></td><td><span class="badge bg-success">${r.status}</span></td></tr>`;
                });
            } else {
                html += '<tr><td colspan="5" class="text-center">لا توجد سجلات بعد</td></tr>';
            }
            html += '</tbody></table>';
            document.getElementById('ledgerContainer').innerHTML = html;
        }

        // تحميل السجل تلقائياً عند فتح اللوحة
        window.onload = loadPersistentLedger;
    </script>
</body>
</html>
'''

index_path = os.path.join(templates_dir, "index.html")
with open(index_path, "w", encoding="utf-8") as f:
    f.write(index_html_code)

print("[+] تم إنشاء لوحة التحكم التفاعلية (templates/index.html) بنجاح.")
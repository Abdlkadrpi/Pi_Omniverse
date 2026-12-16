from flask import Blueprint, jsonify, request
from pqc_fee_router import TripoliOmniverseSmartRouter

# تعريف Blueprint للمسارات المالية وتوزيع الرسوم مع تحديد البادئة العامة للمسارات
fee_bp = Blueprint('fee_bp', __name__, url_prefix='/api/v1')

# تهيئة الموجّه الذكي لعقدة طرابلس والسيادة المالية
router = TripoliOmniverseSmartRouter(
    node_id="TRIPOLI_NODE_v0.6.3", 
    sovereign_wallet="LYO_SOVEREIGN_VAULT_788"
)

@fee_bp.route('/route-fees', methods=['POST'])
def process_network_fees():
    """
    مسار استقبال وتوزيع رسوم المعاملات آلياً بين سيولة LYO وعقدة طرابلس والخزينة السيادية.
    يتسق مع معايير شبكة باي وحماية الحوسبة الكمومية (PQC).
    """
    data = request.json or {}
    tx_id = data.get("transaction_id", "TX_DEFAULT_OMNI")
    
    try:
        fee_amount = float(data.get("fee_amount", 0.10)) # القيمة الافتراضية للرسوم المصغرة
        receipt = router.route_transaction_fees(tx_id=tx_id, fee_amount_usd=fee_amount)
        
        return jsonify({
            "success": True,
            "message": "تم توزيع رسوم المعاملة وتأمينها بنجاح ضد التهديدات الكمومية",
            "data": receipt
        }), 200
        
    except Exception as e:
        return jsonify({
            "success": False,
            "error": str(e)
        }), 400
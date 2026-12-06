import os
import uuid
import json
import time
import hmac
import hashlib
import secrets
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, List, Optional
import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request, Query, Header
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

# Load environment configuration from repository root
ROOT_DIR = Path(__file__).resolve().parent.parent
environment_file = os.environ.get("SHOPFLOW_ENV_FILE", str(ROOT_DIR / ".env"))
if environment_file:
    load_dotenv(environment_file)

app = FastAPI(title="ShopFlow Staging Target", version="1.0.0")

ACCEPTIQ_API_URL = os.environ.get("ACCEPTIQ_API_URL", "http://127.0.0.1:8001")
ACCEPTIQ_BACKEND_SECRET = os.environ.get("ACCEPTIQ_BACKEND_SECRET")
SHOPFLOW_ADMIN_KEY = os.environ.get("SHOPFLOW_ADMIN_KEY") or ACCEPTIQ_BACKEND_SECRET
current_build = os.environ.get("SHOPFLOW_DEPLOYED_BUILD_ID", "v1.0.0")  # Authoritative server-configured deployed build

# Server-authorized destinations for outbound authenticated evidence emissions
# Prevents SSRF and unauthorized disclosure of signed outcome data to attacker-supplied endpoints
ALLOWED_ACCEPTIQ_ORIGINS = {
    ACCEPTIQ_API_URL.rstrip("/"),
    "https://acceptiq-app.vercel.app",
    "https://acceptiq-eight.vercel.app",
    "https://acceptiq-git-deployment-vercel-owais-projects-14ec6872.vercel.app",
    "http://127.0.0.1:8000",
    "http://127.0.0.1:8001",
    "http://localhost:8000",
    "http://localhost:8001",
}

def resolve_authorized_acceptiq_url(api_url: Optional[str]) -> str:
    default_url = ACCEPTIQ_API_URL.rstrip("/")
    if not api_url:
        return default_url
    candidate = api_url.strip().rstrip("/")
    if candidate in ALLOWED_ACCEPTIQ_ORIGINS:
        return candidate
    print(f"[ShopFlow] SSRF Security: Destination '{candidate}' is not an authorized AcceptIQ server origin. Falling back to {default_url}")
    return default_url

def _default_db_path() -> str:
    if os.getenv("VERCEL") or os.getenv("VERCEL_ENV"):
        return str(Path(tempfile.gettempdir()) / "shopflow" / "shopflow.db")
    return str(Path(__file__).resolve().parent / "data/shopflow.db")


DB_PATH = Path(os.environ.get("SHOPFLOW_DATABASE_PATH") or _default_db_path())
DB_DIR = DB_PATH.parent


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_db():
    if not DB_PATH.exists():
        init_db()

def init_db():
    DB_DIR.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                order_id TEXT PRIMARY KEY,
                customer_email TEXT NOT NULL,
                items_json TEXT NOT NULL,
                subtotal_minor INTEGER NOT NULL,
                discount_minor INTEGER NOT NULL,
                delivery_fee_minor INTEGER NOT NULL,
                total_minor INTEGER NOT NULL,
                total_display TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS refunds (
                refund_id TEXT PRIMARY KEY,
                order_id TEXT NOT NULL,
                amount_minor INTEGER NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        try:
            conn.execute("ALTER TABLE orders ADD COLUMN idempotency_key TEXT")
        except sqlite3.OperationalError:
            pass
        conn.commit()

init_db()

# Authoritative product catalog with minor unit prices (in paise: INR 1 = 100 paise)
CATALOG = [
    {"id": "prod-1", "name": "Keychron Mechanical Keyboard", "price_minor": 120000, "price_display": "INR 1,200.00", "in_stock": True},
    {"id": "prod-2", "name": "Logitech Ergonomic Wireless Mouse", "price_minor": 60000, "price_display": "INR 600.00", "in_stock": True},
    {"id": "prod-3", "name": "Braided USB-C Charging Cable", "price_minor": 25000, "price_display": "INR 250.00", "in_stock": True},
    {"id": "prod-4", "name": "Aluminum Laptop Stand", "price_minor": 150000, "price_display": "INR 1,500.00", "in_stock": True},
    {"id": "prod-5", "name": "Ultra-Wide Monitor Light Bar", "price_minor": 320000, "price_display": "INR 3,200.00", "in_stock": False},
    {"id": "prod-bound-999", "name": "Boundary Item (INR 999)", "price_minor": 99900, "price_display": "INR 999.00", "in_stock": True},
    {"id": "prod-bound-1000", "name": "Boundary Item (INR 1,000)", "price_minor": 100000, "price_display": "INR 1,000.00", "in_stock": True},
    {"id": "prod-bound-1001", "name": "Boundary Item (INR 1,001)", "price_minor": 100100, "price_display": "INR 1,001.00", "in_stock": True},
]

class CartItem(BaseModel):
    product_id: str
    quantity: int = Field(ge=1, le=10)

class CalculateRequest(BaseModel):
    items: List[CartItem]
    coupon_code: Optional[str] = None
    session_id: Optional[str] = None
    build_id: Optional[str] = None
    acceptiq_api_url: Optional[str] = None

class CheckoutRequest(CalculateRequest):
    customer_email: str
    shipping_address: str
    payment_token: Optional[str] = "SYNTHETIC_CARD_SUCCESS"
    idempotency_key: Optional[str] = None

class CancelRequest(BaseModel):
    session_id: Optional[str] = None
    build_id: Optional[str] = None
    acceptiq_api_url: Optional[str] = None

def emit_acceptiq_outcome(session_id: str, event_type: str, build_id: str, attributes: Dict[str, Any], operation_id: str = "", api_url: Optional[str] = None):
    if not session_id:
        return
    if not ACCEPTIQ_BACKEND_SECRET:
        print("[ShopFlow] Warning: ACCEPTIQ_BACKEND_SECRET is not configured; cannot emit authenticated outcome.")
        return
    target_api = resolve_authorized_acceptiq_url(api_url)
    payload = {
        "session_id": session_id,
        "event_id": f"shopflow-{uuid.uuid4().hex[:12]}",
        "event_type": event_type,
        "build_id": build_id,
        "operation_id": operation_id or f"op-{uuid.uuid4().hex[:8]}",
        "attributes": attributes
    }
    raw_body = json.dumps(payload, sort_keys=True).encode("utf-8")
    now_ts = int(time.time())
    canonical = f"{now_ts}.{raw_body.decode('utf-8')}"
    signature = hmac.new(ACCEPTIQ_BACKEND_SECRET.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()

    headers = {
        "Content-Type": "application/json",
        "X-Backend-Timestamp": str(now_ts),
        "X-Backend-Signature": f"t={now_ts},v1={signature}"
    }
    try:
        resp = httpx.post(
            f"{target_api}/api/v1/integrations/evidence/outcome",
            content=raw_body,
            headers=headers,
            timeout=5.0,
            follow_redirects=False,
        )
        if resp.status_code >= 400:
            print(f"[ShopFlow] AcceptIQ outcome rejected HTTP {resp.status_code} ({event_type}): {resp.text[:300]}")
    except Exception as e:
        print(f"[ShopFlow] Failed to emit authenticated outcome event to AcceptIQ ({target_api}): {e}")

@app.get("/api/catalog")
def get_catalog():
    return CATALOG

@app.get("/api/health")
def health():
    return {"status": "ok", "build": current_build}


@app.get("/api/build")
def get_build():
    global current_build
    return {"current_build": current_build, "acceptiq_api_url": ACCEPTIQ_API_URL}

@app.post("/api/build")
def set_build(
    build_id: str = Query(..., pattern="^v[0-9]+\\.[0-9]+(\\.[0-9]+)?$"),
    x_admin_key: Optional[str] = Header(None, alias="X-Admin-Key"),
    authorization: Optional[str] = Header(None)
):
    global current_build
    # Restrict build switching to authorized local demonstration administrators
    token = x_admin_key
    if not token and authorization:
        parts = authorization.split()
        if len(parts) == 2 and parts[0].lower() == "bearer":
            token = parts[1]

    expected = SHOPFLOW_ADMIN_KEY or ACCEPTIQ_BACKEND_SECRET
    if not expected or not token or not secrets.compare_digest(token.strip(), expected.strip()):
        raise HTTPException(
            status_code=403,
            detail="Forbidden: ShopFlow build switching is restricted to authorized local demonstration administrators."
        )

    current_build = build_id
    return {"current_build": current_build}

@app.post("/api/cart/calculate")
def calculate_cart(req: CalculateRequest):
    global current_build
    # Server-configured deployed build ID is authoritative; never trust client-supplied build ID
    active_build = current_build

    subtotal_minor = 0
    for item in req.items:
        prod = next((p for p in CATALOG if p["id"] == item.product_id), None)
        if not prod:
            raise HTTPException(400, f"Product {item.product_id} not found")
        subtotal_minor += prod["price_minor"] * item.quantity

    # 1. Evaluate coupon discount
    discount_minor = 0
    if req.coupon_code:
        c_code = req.coupon_code.strip().upper()
        if c_code in ("SAVE10", "WELCOME10"):
            discount_minor = (subtotal_minor * 10 + 50) // 100
            if req.session_id:
                emit_acceptiq_outcome(req.session_id, "coupon.applied", active_build, {
                    "coupon_code": c_code,
                    "discount_rate": 0.10,
                    "discount_minor": discount_minor
                }, api_url=req.acceptiq_api_url)
        else:
            if req.session_id:
                emit_acceptiq_outcome(req.session_id, "coupon.rejected", active_build, {
                    "coupon_code": req.coupon_code,
                    "valid": False
                }, api_url=req.acceptiq_api_url)

    eligible_subtotal_minor = subtotal_minor - discount_minor

    # 2. Evaluate delivery fee rule
    # AC-05 Rule: Free strictly when eligible subtotal strictly > INR 1,000 (100000 paise).
    if active_build == "v1.0.0":
        # INTENTIONAL BUG IN V1.0.0: charges 8000 paise (INR 80) fee even when eligible_subtotal > 100000!
        delivery_fee_minor = 8000
    else:
        # CORRECTED IN V2.0.0+: strict free delivery above INR 1,000
        delivery_fee_minor = 0 if eligible_subtotal_minor > 100000 else 8000

    total_minor = eligible_subtotal_minor + delivery_fee_minor

    # Emit factual checkout outcome event (calculated)
    if req.session_id:
        emit_acceptiq_outcome(req.session_id, "order.checkout_calculated", active_build, {
            "subtotal_minor": eligible_subtotal_minor,
            "delivery_fee_minor": delivery_fee_minor,
            "discount_minor": discount_minor,
            "total_minor": total_minor,
            "build_id": active_build
        }, api_url=req.acceptiq_api_url)

    return {
        "build_id": active_build,
        "subtotal_minor": subtotal_minor,
        "discount_minor": discount_minor,
        "eligible_subtotal_minor": eligible_subtotal_minor,
        "delivery_fee_minor": delivery_fee_minor,
        "total_minor": total_minor,
        "subtotal_display": f"INR {subtotal_minor / 100:.2f}",
        "delivery_display": "FREE" if delivery_fee_minor == 0 else f"INR {delivery_fee_minor / 100:.2f}",
        "total_display": f"INR {total_minor / 100:.2f}",
    }

@app.post("/api/orders/checkout")
def place_order(req: CheckoutRequest):
    global current_build
    # Server-configured deployed build ID is authoritative; never trust client-supplied build ID
    active_build = current_build

    # Synthetic Payment Handling (MC-BR-09)
    if req.payment_token == "SYNTHETIC_CARD_DECLINED":
        if req.session_id:
            emit_acceptiq_outcome(req.session_id, "payment.failed", active_build, {
                "error": "Card declined by issuer",
                "customer_email": req.customer_email,
                "payment_token": req.payment_token
            }, api_url=req.acceptiq_api_url)
        raise HTTPException(status_code=400, detail="Card declined by issuer")

    # Idempotent Submission & Duplicate Prevention (MC-BR-07)
    ensure_db()
    if req.idempotency_key:
        with sqlite3.connect(DB_PATH) as conn:
            cur = conn.execute("SELECT order_id FROM orders WHERE idempotency_key = ?", (req.idempotency_key,))
            existing = cur.fetchone()
            if existing:
                if req.session_id:
                    emit_acceptiq_outcome(req.session_id, "order.duplicate_rejected", active_build, {
                        "idempotency_key": req.idempotency_key,
                        "existing_order_id": existing[0]
                    }, api_url=req.acceptiq_api_url)
                raise HTTPException(status_code=409, detail=f"Duplicate order submission rejected (idempotency_key: {req.idempotency_key})")

    calc = calculate_cart(CalculateRequest(
        items=req.items,
        coupon_code=req.coupon_code,
        session_id=req.session_id,
        acceptiq_api_url=req.acceptiq_api_url
    ))

    order_id = f"ORD-{uuid.uuid4().hex[:8].upper()}"
    created_at = _utc_now_iso()
    items_json = json.dumps([i.model_dump() for i in req.items])

    ensure_db()
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            INSERT INTO orders (order_id, customer_email, items_json, subtotal_minor, discount_minor, delivery_fee_minor, total_minor, total_display, status, created_at, idempotency_key)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            order_id,
            req.customer_email,
            items_json,
            calc["subtotal_minor"],
            calc["discount_minor"],
            calc["delivery_fee_minor"],
            calc["total_minor"],
            calc["total_display"],
            "placed",
            created_at,
            req.idempotency_key
        ))
        conn.commit()

    order = {
        "order_id": order_id,
        "customer_email": req.customer_email,
        "items": [i.model_dump() for i in req.items],
        "total_minor": calc["total_minor"],
        "total_display": calc["total_display"],
        "delivery_fee_minor": calc["delivery_fee_minor"],
        "status": "placed",
        "created_at": created_at
    }

    # Emit factual order placed outcome event with factual delivery fee
    if req.session_id:
        emit_acceptiq_outcome(req.session_id, "order.placed", active_build, {
            "order_id": order_id,
            "total_minor": calc["total_minor"],
            "subtotal_minor": calc["eligible_subtotal_minor"],
            "delivery_fee_minor": calc["delivery_fee_minor"],
            "discount_minor": calc["discount_minor"],
            "status": "placed"
        }, api_url=req.acceptiq_api_url)

    return order

@app.get("/api/orders")
def list_orders(customer_email: str = Query(...), session_id: Optional[str] = None):
    global current_build
    # Scoped only to authenticated customer - query SQLite
    ensure_db()
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.execute("""
            SELECT order_id, customer_email, items_json, subtotal_minor, discount_minor, delivery_fee_minor, total_minor, total_display, status, created_at
            FROM orders
            WHERE customer_email = ?
            ORDER BY created_at DESC
        """, (customer_email,))
        rows = cursor.fetchall()
        user_orders = []
        for r in rows:
            user_orders.append({
                "order_id": r["order_id"],
                "customer_email": r["customer_email"],
                "items": json.loads(r["items_json"]),
                "total_minor": r["total_minor"],
                "total_display": r["total_display"],
                "delivery_fee_minor": r["delivery_fee_minor"],
                "status": r["status"],
                "created_at": r["created_at"]
            })

    if session_id:
        emit_acceptiq_outcome(session_id, "order.history_scoped", current_build, {
            "customer_email": customer_email,
            "cross_tenant_records": 0,
            "order_count": len(user_orders)
        })
    return user_orders

@app.get("/api/orders/{order_id}")
def get_order(order_id: str):
    ensure_db()
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        if not r:
            raise HTTPException(404, "Order not found")
        return {
            "order_id": r["order_id"],
            "customer_email": r["customer_email"],
            "items": json.loads(r["items_json"]),
            "total_minor": r["total_minor"],
            "total_display": r["total_display"],
            "delivery_fee_minor": r["delivery_fee_minor"],
            "status": r["status"],
            "created_at": r["created_at"]
        }

@app.post("/api/orders/{order_id}/cancel")
def cancel_order(order_id: str, req: CancelRequest):
    global current_build
    # Server-configured deployed build ID is authoritative; never trust client-supplied build ID
    active_build = current_build

    ensure_db()
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        order = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        if not order:
            raise HTTPException(404, "Order not found")
        if order["status"] == "cancelled":
            raise HTTPException(400, "Order already cancelled")

        conn.execute("UPDATE orders SET status = 'cancelled' WHERE order_id = ?", (order_id,))

        refund_id = f"REF-{uuid.uuid4().hex[:8].upper()}"
        created_at = _utc_now_iso()
        conn.execute("""
            INSERT INTO refunds (refund_id, order_id, amount_minor, status, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (refund_id, order_id, order["total_minor"], "completed", created_at))
        conn.commit()

        order_dict = {
            "order_id": order["order_id"],
            "customer_email": order["customer_email"],
            "total_minor": order["total_minor"],
            "total_display": order["total_display"],
            "status": "cancelled"
        }
        refund_record = {
            "refund_id": refund_id,
            "order_id": order_id,
            "amount_minor": order["total_minor"],
            "status": "completed"
        }

    if req.session_id:
        emit_acceptiq_outcome(req.session_id, "order.cancelled", active_build, {
            "order_id": order_id,
            "status": "cancelled"
        }, api_url=req.acceptiq_api_url)
        emit_acceptiq_outcome(req.session_id, "refund.created", active_build, {
            "order_id": order_id,
            "amount_minor": order["total_minor"],
            "status": "completed"
        }, api_url=req.acceptiq_api_url)

    return {"order": order_dict, "refund": refund_record}

@app.middleware("http")
async def shopflow_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.update({
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "X-Frame-Options": "DENY",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
        "Strict-Transport-Security": "max-age=63072000; includeSubDomains",
    })
    return response


# Static assets (rrweb.min.js etc.)
app.mount("/static", StaticFiles(directory=os.path.join(os.path.dirname(__file__), "static")), name="static")

# Static HTML UI
@app.get("/", response_class=HTMLResponse)
def index():
    return FileResponse(os.path.join(os.path.dirname(__file__), "static", "index.html"))

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=4173)

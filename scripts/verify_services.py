import httpx

print("1. Verifying AcceptIQ Live Endpoint (http://127.0.0.1:8000/api/v1/health/live):")
try:
    r_live = httpx.get("http://127.0.0.1:8000/api/v1/health/live", timeout=5.0)
    print(f"   Status: {r_live.status_code} | Body: {r_live.text}")
except Exception as e:
    print(f"   Error: {e}")

print("2. Verifying AcceptIQ Readiness Endpoint (http://127.0.0.1:8000/api/v1/health/ready):")
try:
    r_ready = httpx.get("http://127.0.0.1:8000/api/v1/health/ready", timeout=12.0)
    print(f"   Status: {r_ready.status_code} | Body: {r_ready.text}")
except Exception as e:
    print(f"   Error: {e}")

print("3. Verifying AcceptIQ SPA Landing Page (http://127.0.0.1:8000/):")
try:
    r_spa = httpx.get("http://127.0.0.1:8000/", timeout=5.0)
    print(f"   Status: {r_spa.status_code} | Content-Type: {r_spa.headers.get('content-type')}")
except Exception as e:
    print(f"   Error: {e}")

print("4. Verifying ShopFlow Staging Target (http://127.0.0.1:4173/):")
try:
    r_shop = httpx.get("http://127.0.0.1:4173/", timeout=5.0)
    print(f"   Status: {r_shop.status_code} | Content-Type: {r_shop.headers.get('content-type')}")
except Exception as e:
    print(f"   Error: {e}")

import json
import os
from http.cookiejar import CookieJar
from urllib.error import HTTPError
from urllib.request import urlopen
from urllib.request import HTTPCookieProcessor, Request, build_opener


API_BASE = os.environ.get("SHIPSAARTHI_API_URL", "http://127.0.0.1:5002")


def get_json(path):
    with urlopen(f"{API_BASE}{path}", timeout=10) as response:
        if response.status != 200:
            raise RuntimeError(f"Unexpected HTTP status: {response.status}")
        return json.loads(response.read().decode("utf-8"))


def post_json(opener, path, payload):
    request = Request(
        f"{API_BASE}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with opener.open(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


health = get_json("/api/health")
if health.get("status") != "ok":
    raise RuntimeError("Backend health check did not pass.")

auth_status = get_json("/api/auth/status")
email = os.environ.get("SHIPSAARTHI_SMOKE_EMAIL")
password = os.environ.get("SHIPSAARTHI_SMOKE_PASSWORD")

if not email or not password:
    print(f"Backend healthy ({health.get('mode')} mode).")
    if auth_status.get("setup_required"):
        print("Create the first admin account in the app before testing protected APIs.")
    else:
        print("Set SHIPSAARTHI_SMOKE_EMAIL and SHIPSAARTHI_SMOKE_PASSWORD to test protected APIs.")
    raise SystemExit(0)

opener = build_opener(HTTPCookieProcessor(CookieJar()))
try:
    post_json(opener, "/api/auth/login", {"email": email, "password": password})
except HTTPError as error:
    raise RuntimeError(f"Smoke-test login failed: HTTP {error.code}.") from error

queue_request = Request(f"{API_BASE}/api/ndr?status=open&page=1&per_page=5")
with opener.open(queue_request, timeout=10) as response:
    queue = json.loads(response.read().decode("utf-8"))
if not isinstance(queue.get("events"), list):
    raise RuntimeError("NDR queue response is missing its events list.")

print(f"Backend healthy ({health.get('mode')} mode).")
print(f"NDR queue returned {len(queue['events'])} events.")

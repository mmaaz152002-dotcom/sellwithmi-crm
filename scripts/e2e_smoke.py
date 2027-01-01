"""E2E smoke against a running server.
Usage: CRM_URL=http://localhost:8000 CRM_EMAIL=owner@example.com CRM_PASSWORD=... python scripts/e2e_smoke.py
Checks health, login, dashboard, contacts, pipeline, finance, inbox,
automations, projects, search. Exits non-zero on first failure.
"""
import os, sys
import httpx

BASE = os.environ.get("CRM_URL", "http://localhost:8000").rstrip("/")
EMAIL = os.environ.get("CRM_EMAIL", "owner@example.com")
PASSWORD = os.environ.get("CRM_PASSWORD", "")
H = {"X-Requested-With": "XMLHttpRequest"}

def check(name, resp, ok=(200,)):
    status = "PASS" if resp.status_code in ok else "FAIL"
    print(f"{status} {name}: {resp.status_code}")
    if resp.status_code not in ok:
        print(resp.text[:500]); sys.exit(1)
    return resp

def main():
    if not PASSWORD: sys.exit("Set CRM_PASSWORD env var")
    with httpx.Client(base_url=BASE, timeout=30, follow_redirects=True, trust_env=False) as c:
        check("health", c.get("/health"))
        check("health/ready", c.get("/health/ready"))
        me = check("login", c.post("/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD})).json()
        if me.get("requires_2fa"): sys.exit("Account has 2FA; use a non-2FA smoke account or disable for test")
        biz = check("businesses", c.get("/api/v1/businesses")).json()
        assert biz, "no businesses"; bid = biz[0]["id"]
        check("dashboard", c.get(f"/api/v1/businesses/{bid}/analytics/dashboard"))
        check("contacts", c.get(f"/api/v1/businesses/{bid}/contacts"))
        pipes = check("pipelines", c.get(f"/api/v1/businesses/{bid}/pipelines")).json()
        if pipes: check("pipeline board", c.get(f"/api/v1/businesses/{bid}/pipelines/{pipes[0]['id']}/board"))
        check("finance summary", c.get(f"/api/v1/businesses/{bid}/finance/summary"))
        check("inbox", c.get("/api/v1/inbox/conversations"))
        check("automations", c.get(f"/api/v1/businesses/{bid}/automations"))
        check("projects", c.get("/api/v1/projects"))
        check("search", c.get("/api/v1/search", params={"q": "a"}))
        check("calendar", c.get("/api/v1/calendar", params={"date_from":"2027-01-01","date_to":"2027-01-31"}))
    print("E2E smoke: ALL PASS")

if __name__ == "__main__":
    main()

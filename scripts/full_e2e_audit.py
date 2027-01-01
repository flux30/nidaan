"""Run with Python 3.12+. Only submit synthetic data to the audit targets."""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import HTTPRedirectHandler, Request, build_opener

LIVE = "https://nidaan-vwuh.onrender.com"
LOCAL = "http://127.0.0.1:8000"
DASH = "https://nidaan-ten.vercel.app"
BUG = '''"""[E2E_TEST] Calculate the average basket value, in cents."""


def average_cents(orders):
    """Missing amounts count as zero. Amounts may be numeric strings."""
    values = [order["amount_cents"] for order in orders]
    total = sum(values)
    return total // len(orders)


if __name__ == "__main__":
    assert average_cents([]) == 0
    assert average_cents([{}]) == 0
    assert average_cents([{"amount_cents": "12"}, {"amount_cents": 8}]) == 10
'''
CLEAN = BUG.replace(
    'order["amount_cents"]', 'int(order.get("amount_cents", 0))'
).replace("return total // len(orders)", "return total // len(orders) if orders else 0")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Audit:
    def __init__(self, api):
        self.api = api
        self.failed = False
        self.http = build_opener(NoRedirect())

    def check(self, name, ok, detail=""):
        print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}", flush=True)
        self.failed |= not ok

    def request(self, method, url, *, key=None, body=None, expected=(200,), headers=None):
        headers = dict(headers or {})
        if key:
            headers["X-API-Key"] = key
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = Request(url, method=method, headers=headers,
                      data=json.dumps(body).encode() if body is not None else None)
        start = monotonic()
        try:
            try:
                res = self.http.open(req, timeout=100)
            except HTTPError as exc:
                res = exc
            with res:
                status, raw, metadata = res.status, res.read(), res.headers
        except (OSError, URLError) as exc:
            self.check(method + " " + url, False, type(exc).__name__)
            return {}, {}
        self.check(f"{method} {url}", status in expected, f"HTTP {status}, {monotonic()-start:.2f}s")
        if method == "OPTIONS":
            return {}, metadata
        try:
            return json.loads(raw), metadata
        except (ValueError, UnicodeError):
            if url.startswith(DASH + "/"):
                return raw.decode(errors="replace"), metadata
            self.check("JSON API response", False)
            return {}, metadata

    def run(self, args):
        data, _ = self.request("GET", self.api + "/health")
        self.check("health dependencies", isinstance(data, dict) and data.get("database") == data.get("redis") == "connected")
        _, headers = self.request("OPTIONS", self.api + "/incidents", headers={
            "Origin": DASH, "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "x-api-key"})
        self.check("dashboard CORS", headers.get("Access-Control-Allow-Origin") in (DASH, "*"))
        html, _ = self.request("GET", DASH + "/")
        assets = re.findall(r'<script[^>]+src="(/assets/[^"]+\.js)"', html if isinstance(html,str) else "")
        self.check("Vercel module bundle", bool(assets))
        for asset in assets:
            js, _ = self.request("GET", urljoin(DASH, asset))
            self.check("production API wiring", LIVE in js and "localhost:8000" not in js and "127.0.0.1" not in js)

        src = args.demo_dir
        bug = (src / "nidaan_e2e_buggy.py").read_text("utf8") if src else BUG
        clean = (src / "nidaan_e2e_clean.py").read_text("utf8") if src else CLEAN
        if not all(s.startswith('"""[E2E_TEST]') for s in (bug, clean)):
            raise ValueError("Expected labeled synthetic fixtures")
        path = "nidaan_e2e_buggy.py"
        payload = dict(file_path=path, code_snippet=bug, error_log="[E2E_TEST] Evaluate all three assertions and preserve them.")
        url = self.api + "/debug/snippet"
        for bad in (None, "ndn_live_" + "0"*43):
            self.request("POST", url, key=bad, body=payload, expected=(401,403))
        key = os.environ.get("NIDAAN_AUDIT_KEY")
        if not key:
            result, headers = self.request("POST", self.api + "/api-keys/auto", expected=(201, 429))
            if "Retry-After" in headers and not result.get("api_key"):
                print("[WARN] Issuance throttled. Supply an existing NIDAAN_AUDIT_KEY to run authenticated checks.")
                return
            key = result.get("api_key") if isinstance(result,dict) else None
            self.check("automatic credential", bool(re.fullmatch(r"ndn_live_[\w-]{43}", key or "")) and headers.get("Cache-Control") == "no-store")
            label = result.get("label", "") if isinstance(result, dict) else ""
            if re.fullmatch(r"auto-[0-9a-f]{12}", label):
                print("Audit credential label", label)
        if not key:
            return
        response, _ = self.request("POST", url, key=key, body=payload)
        repeated, headers = self.request("POST", url, key=key, body=payload)
        self.check("repeat cache hit", headers.get("X-Nidaan-Cache") == "hit")
        incident = response.get("incident_id")
        self.check("exact initial diagnostic", response.get("has_bug") and response.get("affected_line") in (6,7,8) and response.get("root_cause"), f"line {response.get('affected_line')}")
        if response.get("patch"):
            if args.patch_out:
                args.patch_out.write_bytes(response["patch"].encode())
            self.check("original SHA-256", hashlib.sha256(bug.encode()).hexdigest() == response.get("original_sha256"))
            if shutil.which("git"):
                with tempfile.TemporaryDirectory() as temp:
                    file = Path(temp, path)
                    file.write_bytes(bug.encode())
                    applied = subprocess.run(
                        ["git", "apply", "--include=" + path, "-"], cwd=temp,
                        input=response["patch"].encode(), capture_output=True,
                    )
                    self.check("patch applies to original and reproduces corrected code",
                               applied.returncode == 0 and file.read_bytes() ==
                               (response.get("corrected_code") or "").encode())
            else:
                print("[WARN] Install Git to verify the diff against a temporary copy")
        else:
            self.check("runnable patch available", False)
        if incident:
            print("Editor audit incident",incident)
            rows, _ = self.request("GET", self.api+"/incidents",key=key)
            self.check("owner feed and deduplication", any(r["id"]==incident and r["source"]=="vscode" for r in rows) and incident==repeated.get("incident_id"))
            self.request("POST",self.api+f"/incidents/{incident}/open-pr",key=key,expected=(403,))
        else:
            self.check("dashboard synchronization",False)
        if response.get("has_bug"):
            for failure, line in [
                ("KeyError: 'amount_cents', missing key in an empty dictionary.", 6),
                ("TypeError: unsupported operand type(s) for +: 'int' and 'str'", 7),
                ("ZeroDivisionError: integer division or modulo by zero", 8),
            ]:
                focused, _ = self.request("POST",url,key=key,body=dict(
                    payload,error_log="[E2E_TEST] " + failure,report_to_dashboard=False))
                self.check(failure,focused.get("affected_line")==line and bool(focused.get("root_cause")),
                           f"expected line {line}, got {focused.get('affected_line')}")
        for name, code, expected, line in [
            ("clean.py",clean,200,None),("empty.py","",422,None),("syntax.py","def increment(x)\n    return x + 1\n",200,1),
            ("sample.js","const double = n => n * 2;\n",200,None),("unicode.py",'def greet():\n    return "नमस्ते"\n',200,None),
            ("large.py","x"*24001,422,None)]:
            result,_ = self.request("POST",url,key=key,body=dict(payload,file_path="[E2E_TEST]/"+name,code_snippet=code,error_log="",report_to_dashboard=False),expected=(expected,))
            if expected == 200:
                self.check(name, result.get("has_bug") is (line is not None) and result.get("affected_line")==line)
        webhook = self.api+"/webhook/incident"
        self.request("POST",webhook,key=key,body={},expected=(403,))
        admin = os.environ.get("NIDAAN_AUDIT_ADMIN")
        if self.api==LOCAL:
            admin = admin or os.environ.get("API_KEY")
        if admin:
            self.request("POST",webhook,key=admin,body={},expected=(422,))
            record,_ = self.request("POST",webhook,key=admin,body={
                "service_name":"[E2E_TEST] basket","timestamp":datetime.now(timezone.utc).isoformat(),
                "logs":"[E2E_TEST] ZeroDivisionError in nidaan_e2e_buggy.py line 8. Empty orders should return 0.\n"+bug,
                "stack_trace":'File "nidaan_e2e_buggy.py", line 8\nZeroDivisionError: integer division or modulo by zero'},expected=(202,))
            wid = record.get("incident_id")
            if wid:
                print("Webhook audit incident",wid,flush=True)
                detail = {}
                for _ in range(45):
                    detail,_ = self.request("GET",self.api+f"/incidents/{wid}",key=admin)
                    if detail.get("status") in ("failed","completed"):
                        break
                    sleep(4)
                self.check("persisted webhook investigation",detail.get("source")=="webhook" and detail.get("status")=="completed")
                if args.draft and detail.get("status")=="completed":
                    if self.api!=LOCAL or (os.environ.get("GITHUB_REPO") or os.environ.get("GITHUB_REPOSITORY","")).lower()!="flux30/nidaan-demo-app":
                        raise ValueError("Draft workflow requires the verified local demo target")
                    result,_ = self.request("POST",self.api+f"/incidents/{wid}/open-pr",key=admin)
                    pr = result.get("draft_pr_url","")
                    self.check("demo draft PR URL",bool(re.fullmatch(r"https://github.com/flux30/nidaan-demo-app/pull/\d+",pr)),pr if pr.startswith("https://github.com/flux30/nidaan-demo-app/pull/") else "")
        else:
            print("[WARN] No audit admin credential for this target")
        if args.local_keys:
            if self.api!=LOCAL:
                raise ValueError("Local key administration requires loopback API")
            import sys
            cli = [sys.executable,"-m","scripts.manage_api_keys"]
            issued = subprocess.check_output(cli+["issue","--email","codex-e2e@local","--limit","1"],text=True)
            kid = re.search(r"ID\s*:\s*([\w-]+)",issued)[1]
            limited = re.search(r"ndn_live_[\w-]{43}",issued)[0]
            try:
                self.request("POST",url,key=limited,body=payload)
                self.request("POST",url,key=limited,body=payload,expected=(429,))
            finally:
                subprocess.run(cli+["revoke","--id",kid],check=True,stdout=subprocess.DEVNULL)
            self.request("POST",url,key=limited,body=payload,expected=(401,403))
        else:
            print("[WARN] Quota/revocation require --local-keys inside the API container")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", choices=[LIVE, LOCAL], default=LIVE)
    parser.add_argument("--demo-dir",type=Path)
    parser.add_argument("--patch-out",type=Path)
    parser.add_argument("--local-keys",action="store_true")
    parser.add_argument("--draft",action="store_true")
    args = parser.parse_args()
    audit = Audit(args.api)
    audit.run(args)
    raise SystemExit(int(audit.failed))

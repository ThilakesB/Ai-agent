"""Local synthetic HTTP load test on a fresh, ephemeral Rack."""
from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep

import httpx

MIX = [
    ("Show the sanctioned amount", {"sanctioned_amount"}),
    ("Show the interest rate", {"interest_rate"}),
    ("What is the account number?", {"account_number"}),
    ("What is the full name?", {"full_name"}),
    ("What is the loan type?", {"product_type"}),
    ("What is the UPI ID?", {"upi_id"}),
    ("Show the tenure", {"tenure_months"}),
    ("What does the sanction letter say about early repayment?", {"passage"}),
    ("Explain repayment", {"passage"}),
    ("Show the interest rate and explain repayment", {"interest_rate", "passage"}),
]


def post(client, idx, deadline):
    sleep(max(0, deadline - monotonic()))
    question, expected = MIX[idx % len(MIX)]
    start = monotonic()
    try:
        res = client.post("/api/query", json={"loan_id": "L001", "question": question})
        res.raise_for_status()
        payload = res.json()
        fields = {c["field_name"] for c in payload["citations"]}
        if "Early repayment is permitted without penalty." in payload["answer"]:
            fields.add("passage")
        valid = expected <= fields and len(payload["citations"]) >= len(expected)
    except (httpx.HTTPError, KeyError, ValueError):
        valid = False
    return monotonic()-start, valid


def intake(client, start):
    import synthetic
    # A separate authorized loan keeps the query mix stable during intake.
    client.post("/api/demo/officer").raise_for_status()
    for i in range(5):
        blob = synthetic.render("kyc", {"full_name": "Anaya Sen", "address": f"{i} Synthetic Street"}, "png")
        sleep(max(0, start + i*2 - monotonic()))
        response = client.post("/api/upload", data={"loan_id": "L003"},
                               files={"files": ("test.png", blob, "image/png")})
        response.raise_for_status()
        if response.json()[0]["status"] != "processing":
            raise RuntimeError("Background upload failed")


def run(base):
    with (httpx.Client(base_url=base, timeout=12, trust_env=False) as client,
          httpx.Client(base_url=base, timeout=12, trust_env=False) as officer):
        for _ in range(300):
            try:
                client.get("/api/me").raise_for_status()
                break
            except httpx.TransportError:
                sleep(.1)
        else:
            raise RuntimeError("App failed to start")
        with ThreadPoolExecutor(max_workers=52) as executor:
            start = monotonic()+.4
            uploads = executor.submit(intake, officer, start)
            futures = [executor.submit(post, client, i, start+i/10) for i in range(100)]
            results = [job.result() for job in futures]
            uploads.result()
    times = sorted(t for t, ok in results if ok)
    p95 = times[math.ceil(.95*len(times))-1] if times else None
    report = dict(attempts=len(results), errors=len(results)-len(times), p95_seconds=p95,
                  rate_per_second=10, concurrent_uploads=5)
    print(json.dumps(report))
    return int(report["errors"] != 0 or p95 is None or p95 >= 5)


if __name__ == "__main__":
    private = Path.cwd() / ".local"
    private.mkdir(mode=0o700, exist_ok=True)
    with TemporaryDirectory(dir=private) as root, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        # Pass the bound socket so no port can be claimed between checks.
        env = {k: v for k, v in os.environ.items()
               if k != "DATABASE_URL" and not k.startswith("RACK_")}
        env.update(RACK_DIR=root, RACK_DEMO="1")
        server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app:app",
                                   "--no-proxy-headers", "--no-access-log",
                                   "--fd", str(sock.fileno())],
                                  cwd=Path(__file__).parent, env=env, pass_fds=(sock.fileno(),))
        try:
            raise SystemExit(run(f"http://127.0.0.1:{port}"))
        finally:
            server.terminate()
            server.wait(timeout=45)

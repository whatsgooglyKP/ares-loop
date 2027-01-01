#!/usr/bin/env python3
"""Optional producer: enqueue synthetic ares-loop verification jobs to a local AWS emulator.

The Python core stays zero-dependency. This script uses only the standard library
and talks to LocalStack (SQS + S3) with dummy emulator credentials. It never
contacts real AWS and never uses personal data.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import hmac
import json
import os
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ares_loop.schema import VerifiedMetric  # noqa: E402
from ares_loop.verifier import verify_metric  # noqa: E402

DEFAULT_ENDPOINT = "http://127.0.0.1:4566"
DEFAULT_REGION = "us-east-1"
DEFAULT_BUCKET = "ares-jobs"
DEFAULT_QUEUE = "ares-verify"


def synthetic_jobs(count: int, delay_ms: int = 0) -> list[dict]:
    """Build fictional claim-verification jobs that exercise the ares-loop gate."""
    jobs = []
    evidence = "Synthetic jitter bench: p50 **1.810 µs**, p95 **3.564 µs**, p99 12.0 µs\n"
    quote = "p50 **1.810 µs**, p95 **3.564 µs**"
    for i in range(count):
        value = 1.81 if i % 2 == 0 else 9.99
        jobs.append(
            {
                "job_id": f"synth-{i + 1:03d}",
                "project_id": "synth-cache-lab",
                "delay_ms": delay_ms,
                "metrics": [
                    {
                        "name": "p50 latency",
                        "value": value,
                        "unit": "us",
                        "evidence_file": "README.md",
                        "evidence_quote": quote,
                    }
                ],
                "evidence": {"README.md": evidence},
                "expected_pass": value == 1.81,
            }
        )
    return jobs


def check_against_python_verifier(job: dict) -> bool:
    """Re-run the stdlib claim verifier on the synthetic evidence bundle."""
    metric = job["metrics"][0]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, body in job["evidence"].items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8")
        verdict = verify_metric(
            VerifiedMetric(
                name=metric["name"],
                value=float(metric["value"]),
                unit=metric["unit"],
                evidence_file=metric["evidence_file"],
                evidence_quote=metric["evidence_quote"],
            ),
            root,
        )
        return verdict.passed


def _sign(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _signing_key(secret: str, datestamp: str, region: str, service: str) -> bytes:
    k_date = _sign(("AWS4" + secret).encode("utf-8"), datestamp)
    k_region = _sign(k_date, region)
    k_service = _sign(k_region, service)
    return _sign(k_service, "aws4_request")


def aws_request(
    method: str,
    url: str,
    body: bytes,
    service: str,
    region: str,
    access_key: str,
    secret_key: str,
    content_type: str,
    extra_headers: dict[str, str] | None = None,
) -> bytes:
    parsed = urllib.parse.urlparse(url)
    now = dt.datetime.now(dt.UTC)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    datestamp = now.strftime("%Y%m%d")
    payload_hash = hashlib.sha256(body).hexdigest()
    headers = {
        "host": parsed.netloc,
        "content-type": content_type,
        "x-amz-content-sha256": payload_hash,
        "x-amz-date": amz_date,
    }
    if extra_headers:
        headers.update({k.lower(): v for k, v in extra_headers.items()})
    signed_header_keys = sorted(headers)
    canonical_headers = "".join(f"{k}:{headers[k]}\n" for k in signed_header_keys)
    signed_headers = ";".join(signed_header_keys)
    canonical_query = parsed.query
    canonical_uri = urllib.parse.quote(parsed.path or "/", safe="/-_.~")
    canonical_request = "\n".join(
        [method, canonical_uri, canonical_query, canonical_headers, signed_headers, payload_hash]
    )
    credential_scope = f"{datestamp}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            credential_scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )
    signature = hmac.new(
        _signing_key(secret_key, datestamp, region, service),
        string_to_sign.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    headers["authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    req = urllib.request.Request(url, data=body if method != "GET" else None, method=method)
    for key, value in headers.items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise SystemExit(f"{method} {url} failed: HTTP {exc.code} {detail}") from exc


def ensure_bucket(endpoint: str, bucket: str, region: str, access_key: str, secret_key: str) -> None:
    url = f"{endpoint.rstrip('/')}/{bucket}"
    try:
        aws_request("PUT", url, b"", "s3", region, access_key, secret_key, "application/octet-stream")
    except SystemExit as exc:
        if "BucketAlreadyOwnedByYou" not in str(exc) and "BucketAlreadyExists" not in str(exc):
            raise


def put_object(
    endpoint: str, bucket: str, key: str, body: bytes, region: str, access_key: str, secret_key: str
) -> None:
    quoted = urllib.parse.quote(key, safe="/-_.~")
    url = f"{endpoint.rstrip('/')}/{bucket}/{quoted}"
    aws_request("PUT", url, body, "s3", region, access_key, secret_key, "application/json")


def queue_url(endpoint: str, queue: str, region: str, access_key: str, secret_key: str) -> str:
    body = urllib.parse.urlencode({"Action": "CreateQueue", "QueueName": queue, "Version": "2012-11-05"}).encode()
    xml = aws_request(
        "POST",
        endpoint.rstrip("/") + "/",
        body,
        "sqs",
        region,
        access_key,
        secret_key,
        "application/x-www-form-urlencoded",
    ).decode()
    start = xml.find("<QueueUrl>")
    end = xml.find("</QueueUrl>")
    if start < 0 or end < 0:
        raise SystemExit(f"could not create queue {queue}: {xml}")
    raw = xml[start + len("<QueueUrl>") : end]
    parsed = urllib.parse.urlparse(raw)
    endpoint_parsed = urllib.parse.urlparse(endpoint)
    return urllib.parse.urlunparse(
        (endpoint_parsed.scheme, endpoint_parsed.netloc, parsed.path, "", parsed.query, "")
    )


def send_message(
    endpoint: str, qurl: str, message: str, region: str, access_key: str, secret_key: str
) -> None:
    body = urllib.parse.urlencode(
        {"Action": "SendMessage", "QueueUrl": qurl, "MessageBody": message, "Version": "2012-11-05"}
    ).encode()
    aws_request(
        "POST",
        endpoint.rstrip("/") + "/",
        body,
        "sqs",
        region,
        access_key,
        secret_key,
        "application/x-www-form-urlencoded",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=8)
    parser.add_argument("--delay-ms", type=int, default=0)
    parser.add_argument("--endpoint", default=os.environ.get("AWS_ENDPOINT_URL", DEFAULT_ENDPOINT))
    parser.add_argument("--bucket", default=os.environ.get("ARES_BUCKET", DEFAULT_BUCKET))
    parser.add_argument("--queue", default=os.environ.get("ARES_QUEUE", DEFAULT_QUEUE))
    parser.add_argument("--dry-run", action="store_true", help="print jobs and skip the emulator")
    args = parser.parse_args(argv)

    jobs = synthetic_jobs(args.count, delay_ms=args.delay_ms)
    for job in jobs:
        passed = check_against_python_verifier(job)
        if passed != job["expected_pass"]:
            raise SystemExit(f"python verifier mismatch for {job['job_id']}: {passed} != {job['expected_pass']}")
        job.pop("expected_pass")

    if args.dry_run:
        print(json.dumps(jobs, indent=2, ensure_ascii=False))
        return 0

    access_key = os.environ.get("AWS_ACCESS_KEY_ID", "test")
    secret_key = os.environ.get("AWS_SECRET_ACCESS_KEY", "test")
    region = os.environ.get("AWS_REGION", DEFAULT_REGION)
    ensure_bucket(args.endpoint, args.bucket, region, access_key, secret_key)
    qurl = queue_url(args.endpoint, args.queue, region, access_key, secret_key)
    for job in jobs:
        key = f"inputs/{job['job_id']}.json"
        put_object(
            args.endpoint,
            args.bucket,
            key,
            json.dumps(job, ensure_ascii=False).encode("utf-8"),
            region,
            access_key,
            secret_key,
        )
        envelope = {"job_id": job["job_id"], "input_key": key, "result_key": f"results/{job['job_id']}.json"}
        send_message(args.endpoint, qurl, json.dumps(envelope), region, access_key, secret_key)
        print(f"enqueued {job['job_id']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

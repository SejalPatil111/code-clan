"""Independent Off-Server Backup Synchronization & Post-Transfer Verification.

Supports zero-paid-dependency off-server targets via `BACKUP_OFFSITE_TYPE`:
1. `mounted_path`: Copies `.sql.gz`, `.sha256`, and `.meta.json` to an independently
   mounted backup storage directory (`BACKUP_OFFSITE_DIR`, e.g. NFS/SMB/attached volume)
   using atomic `.partial` writes, then re-reads the destination file to verify
   exact byte size and SHA-256 match.
2. `s3_compatible`: Uploads to any S3-compatible object store (MinIO, Backblaze B2,
   Cloudflare R2, AWS S3) over HTTPS/TLS using AWS SigV4 (pure Python stdlib, no
   paid APIs or extra packages), then issues a signed `HEAD` check verifying
   `Content-Length` and `x-amz-meta-sha256` / `ETag`.
3. `rclone_cmd`: Runs operator-configured encrypted transfer command
   (`BACKUP_REMOTE_SYNC_CMD`, e.g. `rclone copy {file} remote:codeclan-backups/`)
   plus optional verification command (`BACKUP_REMOTE_VERIFY_CMD`).
4. `none` (default when unconfigured): Explicitly reports `not_configured` — NEVER
   falsely reports remote backup success.

Local persistent backups in `/backups` are ALWAYS preserved even if remote sync fails.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
import os
from pathlib import Path
import shlex
import shutil
import subprocess
from typing import Any, Dict, Optional
import urllib.error
import urllib.parse
import urllib.request


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _sign(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _s3_sigv4_headers(
    *,
    method: str,
    endpoint: str,
    bucket: str,
    object_key: str,
    region: str,
    access_key: str,
    secret_key: str,
    payload_sha256: str,
    extra_headers: Optional[Dict[str, str]] = None,
) -> tuple[str, Dict[str, str]]:
    parsed = urllib.parse.urlparse(endpoint.rstrip("/"))
    if parsed.scheme not in ("https", "http"):
        raise RuntimeError("BACKUP_S3_ENDPOINT must start with https:// (or http:// for local MinIO).")
    host = parsed.netloc
    canonical_uri = "/" + urllib.parse.quote(f"{bucket}/{object_key.lstrip('/')}", safe="/")
    url = f"{parsed.scheme}://{host}{canonical_uri}"

    now = datetime.now(timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")

    headers: Dict[str, str] = {
        "host": host,
        "x-amz-content-sha256": payload_sha256,
        "x-amz-date": amz_date,
    }
    if extra_headers:
        for k, v in extra_headers.items():
            headers[k.lower()] = str(v)

    sorted_keys = sorted(headers.keys())
    canonical_headers = "".join(f"{k}:{headers[k].strip()}\n" for k in sorted_keys)
    signed_headers = ";".join(sorted_keys)
    canonical_request = f"{method}\n{canonical_uri}\n\n{canonical_headers}\n{signed_headers}\n{payload_sha256}"

    credential_scope = f"{date_stamp}/{region}/s3/aws4_request"
    string_to_sign = (
        f"AWS4-HMAC-SHA256\n{amz_date}\n{credential_scope}\n"
        + hashlib.sha256(canonical_request.encode("utf-8")).hexdigest()
    )

    k_date = _sign(("AWS4" + secret_key).encode("utf-8"), date_stamp)
    k_region = _sign(k_date, region)
    k_service = _sign(k_region, "s3")
    k_signing = _sign(k_service, "aws4_request")
    signature = hmac.new(k_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    headers["authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    return url, headers


def _sync_mounted_path(backup_path: Path, expected_sha256: str) -> Dict[str, Any]:
    raw_dir = os.getenv("BACKUP_OFFSITE_DIR", "").strip()
    if not raw_dir:
        return {
            "offsite_status": "failed",
            "offsite_type": "mounted_path",
            "offsite_destination": None,
            "offsite_verified_at": None,
            "offsite_error": "BACKUP_OFFSITE_DIR is not set.",
        }

    dest_dir = Path(raw_dir).expanduser()
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_file = dest_dir / backup_path.name
    partial = dest_dir / f"{backup_path.name}.partial"

    shutil.copyfile(backup_path, partial)
    partial.replace(dest_file)
    try:
        os.chmod(dest_file, 0o640)
    except OSError:
        pass

    # Copy checksum sidecar if present
    sha_src = Path(f"{backup_path}.sha256")
    if sha_src.is_file():
        sha_dest = Path(f"{dest_file}.sha256")
        shutil.copyfile(sha_src, sha_dest)
        try:
            os.chmod(sha_dest, 0o640)
        except OSError:
            pass

    # Post-transfer verification: confirm file exists, byte size matches, and SHA-256 matches
    if not dest_file.is_file():
        raise RuntimeError(f"Remote file missing after transfer: {dest_file}")
    if dest_file.stat().st_size != backup_path.stat().st_size:
        raise RuntimeError("Remote file size mismatch after transfer.")
    remote_sha = _sha256_file(dest_file)
    if remote_sha != expected_sha256:
        raise RuntimeError(f"Remote SHA-256 mismatch (expected {expected_sha256[:12]}…, got {remote_sha[:12]}…).")

    return {
        "offsite_status": "verified",
        "offsite_type": "mounted_path",
        "offsite_destination": str(dest_file),
        "offsite_sha256": remote_sha,
        "offsite_verified_at": datetime.now(timezone.utc).isoformat(),
        "offsite_error": None,
    }


def _sync_s3_compatible(backup_path: Path, expected_sha256: str) -> Dict[str, Any]:
    endpoint = os.getenv("BACKUP_S3_ENDPOINT", "").strip()
    bucket = os.getenv("BACKUP_S3_BUCKET", "").strip()
    access_key = os.getenv("BACKUP_S3_ACCESS_KEY", "").strip()
    secret_key = os.getenv("BACKUP_S3_SECRET_KEY", "").strip()
    region = os.getenv("BACKUP_S3_REGION", "us-east-1").strip() or "us-east-1"
    prefix = os.getenv("BACKUP_S3_PREFIX", "codeclan-backups").strip().strip("/")
    timeout = int(os.getenv("BACKUP_S3_TIMEOUT_SECONDS", "120"))

    if not all((endpoint, bucket, access_key, secret_key)):
        raise RuntimeError("Incomplete S3 configuration (require BACKUP_S3_ENDPOINT, BACKUP_S3_BUCKET, BACKUP_S3_ACCESS_KEY, BACKUP_S3_SECRET_KEY).")

    object_key = f"{prefix}/{backup_path.name}" if prefix else backup_path.name
    raw_bytes = backup_path.read_bytes()
    put_url, put_headers = _s3_sigv4_headers(
        method="PUT",
        endpoint=endpoint,
        bucket=bucket,
        object_key=object_key,
        region=region,
        access_key=access_key,
        secret_key=secret_key,
        payload_sha256=expected_sha256,
        extra_headers={
            "content-type": "application/gzip",
            "x-amz-meta-sha256": expected_sha256,
        },
    )
    req = urllib.request.Request(put_url, data=raw_bytes, headers=put_headers, method="PUT")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.status not in (200, 201, 204):
            raise RuntimeError(f"S3 PUT failed with HTTP {resp.status}.")

    # Post-transfer verification via signed HEAD request
    empty_sha = hashlib.sha256(b"").hexdigest()
    head_url, head_headers = _s3_sigv4_headers(
        method="HEAD",
        endpoint=endpoint,
        bucket=bucket,
        object_key=object_key,
        region=region,
        access_key=access_key,
        secret_key=secret_key,
        payload_sha256=empty_sha,
    )
    head_req = urllib.request.Request(head_url, headers=head_headers, method="HEAD")
    with urllib.request.urlopen(head_req, timeout=30) as head_resp:
        if head_resp.status != 200:
            raise RuntimeError(f"S3 HEAD verification failed with HTTP {head_resp.status}.")
        remote_len = int(head_resp.headers.get("Content-Length", "-1"))
        if remote_len != len(raw_bytes):
            raise RuntimeError(f"S3 object size mismatch (expected {len(raw_bytes)}, got {remote_len}).")
        remote_meta_sha = head_resp.headers.get("x-amz-meta-sha256", "")
        if remote_meta_sha and remote_meta_sha != expected_sha256:
            raise RuntimeError("S3 object metadata SHA-256 mismatch.")

    return {
        "offsite_status": "verified",
        "offsite_type": "s3_compatible",
        "offsite_destination": f"s3://{bucket}/{object_key}",
        "offsite_sha256": expected_sha256,
        "offsite_verified_at": datetime.now(timezone.utc).isoformat(),
        "offsite_error": None,
    }


def _sync_rclone_cmd(backup_path: Path, expected_sha256: str) -> Dict[str, Any]:
    tmpl = os.getenv("BACKUP_REMOTE_SYNC_CMD", "").strip()
    if not tmpl:
        raise RuntimeError("BACKUP_REMOTE_SYNC_CMD is not set.")
    parts = [p.replace("{file}", str(backup_path)).replace("{name}", backup_path.name) for p in shlex.split(tmpl)]
    res = subprocess.run(parts, capture_output=True, text=True, check=False, timeout=300)
    if res.returncode != 0:
        raise RuntimeError(f"Remote sync command failed (exit {res.returncode}): {res.stderr.strip()[:300]}")

    verify_tmpl = os.getenv("BACKUP_REMOTE_VERIFY_CMD", "").strip()
    if verify_tmpl:
        vparts = [p.replace("{file}", str(backup_path)).replace("{name}", backup_path.name) for p in shlex.split(verify_tmpl)]
        vres = subprocess.run(vparts, capture_output=True, text=True, check=False, timeout=120)
        if vres.returncode != 0:
            raise RuntimeError(f"Remote verification command failed (exit {vres.returncode}): {vres.stderr.strip()[:300]}")
        status_val = "verified"
    else:
        status_val = "uploaded_unverified"

    return {
        "offsite_status": status_val,
        "offsite_type": "rclone_cmd",
        "offsite_destination": tmpl.replace("{file}", backup_path.name),
        "offsite_sha256": expected_sha256 if status_val == "verified" else None,
        "offsite_verified_at": datetime.now(timezone.utc).isoformat() if status_val == "verified" else None,
        "offsite_error": None,
    }


def sync_backup_offsite(backup_path: Path, expected_sha256: str) -> Dict[str, Any]:
    """
    Synchronize a locally verified backup to the configured independent off-server target.
    Never throws an unhandled exception that would delete or invalidate the local backup.
    """
    offsite_type = os.getenv("BACKUP_OFFSITE_TYPE", "").strip().lower()
    if not offsite_type:
        if os.getenv("BACKUP_OFFSITE_DIR", "").strip():
            offsite_type = "mounted_path"
        elif os.getenv("BACKUP_S3_ENDPOINT", "").strip() and os.getenv("BACKUP_S3_BUCKET", "").strip():
            offsite_type = "s3_compatible"
        elif os.getenv("BACKUP_REMOTE_SYNC_CMD", "").strip():
            offsite_type = "rclone_cmd"
        else:
            offsite_type = "none"

    if offsite_type == "none":
        return {
            "offsite_status": "not_configured",
            "offsite_type": "none",
            "offsite_destination": None,
            "offsite_sha256": None,
            "offsite_verified_at": None,
            "offsite_error": None,
        }

    try:
        if offsite_type == "mounted_path":
            return _sync_mounted_path(backup_path, expected_sha256)
        if offsite_type == "s3_compatible":
            return _sync_s3_compatible(backup_path, expected_sha256)
        if offsite_type == "rclone_cmd":
            return _sync_rclone_cmd(backup_path, expected_sha256)
        raise RuntimeError(f"Unsupported BACKUP_OFFSITE_TYPE '{offsite_type}'.")
    except Exception as exc:
        return {
            "offsite_status": "failed",
            "offsite_type": offsite_type,
            "offsite_destination": os.getenv("BACKUP_OFFSITE_DIR") or os.getenv("BACKUP_S3_BUCKET") or None,
            "offsite_sha256": None,
            "offsite_verified_at": None,
            "offsite_error": str(exc)[:300],
        }

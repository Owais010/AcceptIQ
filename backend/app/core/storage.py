import io
import logging
import mimetypes
import os
from pathlib import Path
from typing import Dict, Optional, Tuple
import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

BUCKET_DOCUMENTS = "acceptiq-documents"
BUCKET_EVIDENCE = "acceptiq-evidence"
BUCKET_REPORTS = "acceptiq-reports"


def get_tenant_storage_path(
    org_id: str,
    project_id: str,
    resource_id: str,
    filename: str,
) -> str:
    """Generate a clean tenant-isolated path: {org_id}/{project_id}/{resource_id}/{filename}"""
    safe_filename = Path(filename).name.replace(" ", "_")
    return f"{org_id}/{project_id}/{resource_id}/{safe_filename}"


class StorageService:
    def __init__(self):
        self.supabase_url = settings.SUPABASE_URL.rstrip("/") if settings.SUPABASE_URL else None
        self.service_key = settings.SUPABASE_SERVICE_ROLE_KEY
        self._supabase_client = None
        if self.supabase_url and self.service_key:
            try:
                from supabase import create_client
                self._supabase_client = create_client(self.supabase_url, self.service_key)
            except Exception as e:
                logger.warning(f"Could not initialize Supabase SDK client: {e}")

    @property
    def is_supabase_enabled(self) -> bool:
        return bool(self.supabase_url and self.service_key)

    def upload_file(
        self,
        bucket: str,
        path: str,
        content: bytes,
        content_type: Optional[str] = None,
    ) -> str:
        """
        Uploads file content to Supabase Storage if configured,
        or stores locally on disk.
        Returns the persistent storage identifier/path.
        """
        if not content_type:
            content_type, _ = mimetypes.guess_type(path)
            if not content_type:
                content_type = "application/octet-stream"

        if self.is_supabase_enabled:
            if self._supabase_client:
                try:
                    self._supabase_client.storage.from_(bucket).upload(
                        path=path,
                        file=content,
                        file_options={"content-type": content_type, "upsert": "true"},
                    )
                    logger.info(f"Uploaded to Supabase Storage via SDK: {bucket}/{path}")
                    return f"supabase://{bucket}/{path}"
                except Exception as e:
                    logger.warning(f"Supabase SDK upload failed: {e}. Trying REST endpoint...")

            url = f"{self.supabase_url}/storage/v1/object/{bucket}/{path}"
            headers = {
                "apikey": self.service_key,
                "Authorization": f"Bearer {self.service_key}",
                "Content-Type": content_type,
                "x-upsert": "true",
            }
            try:
                with httpx.Client(timeout=30.0) as client:
                    resp = client.post(url, content=content, headers=headers)
                    if resp.status_code in (200, 201):
                        logger.info(f"Uploaded to Supabase Storage via REST: {bucket}/{path}")
                        return f"supabase://{bucket}/{path}"
                    else:
                        logger.warning(
                            f"Supabase Storage upload returned {resp.status_code}: {resp.text}. Falling back to local storage."
                        )
            except Exception as e:
                logger.warning(f"Supabase Storage upload failed: {e}. Falling back to local storage.")

        # Local fallback
        local_dir = settings.storage_path / bucket
        local_path = local_dir / path
        local_path.parent.mkdir(parents=True, exist_ok=True)
        local_path.write_bytes(content)
        return str(local_path)

    def download_file(self, storage_path: str) -> Tuple[bytes, str]:
        """
        Downloads file from Supabase Storage or local disk.
        Returns (content_bytes, content_type).
        """
        if storage_path.startswith("supabase://"):
            parts = storage_path.replace("supabase://", "", 1).split("/", 1)
            bucket, obj_path = parts[0], parts[1]
            if self.is_supabase_enabled:
                if self._supabase_client:
                    try:
                        content = self._supabase_client.storage.from_(bucket).download(obj_path)
                        ct, _ = mimetypes.guess_type(obj_path)
                        return content, ct or "application/octet-stream"
                    except Exception as e:
                        logger.warning(f"Supabase SDK download failed: {e}. Trying REST endpoint...")

                url = f"{self.supabase_url}/storage/v1/object/authenticated/{bucket}/{obj_path}"
                headers = {
                    "apikey": self.service_key,
                    "Authorization": f"Bearer {self.service_key}",
                }
                with httpx.Client(timeout=30.0) as client:
                    resp = client.get(url, headers=headers)
                    if resp.status_code == 200:
                        ct = resp.headers.get("Content-Type", "application/octet-stream")
                        return resp.content, ct

        # Check local filesystem
        p = Path(storage_path)
        if p.is_file():
            ct, _ = mimetypes.guess_type(str(p))
            return p.read_bytes(), ct or "application/octet-stream"

        raise FileNotFoundError(f"Storage object not found: {storage_path}")

    def create_signed_url(self, storage_path: str, expires_in: int = 3600) -> Optional[str]:
        """Generate a time-limited signed URL for authorized direct download."""
        if storage_path.startswith("supabase://") and self.is_supabase_enabled:
            parts = storage_path.replace("supabase://", "", 1).split("/", 1)
            bucket, obj_path = parts[0], parts[1]
            if self._supabase_client:
                try:
                    res = self._supabase_client.storage.from_(bucket).create_signed_url(obj_path, expires_in)
                    if isinstance(res, dict) and (res.get("signedURL") or res.get("signedUrl")):
                        return res.get("signedURL") or res.get("signedUrl")
                except Exception as e:
                    logger.warning(f"Supabase SDK create_signed_url failed: {e}")

            url = f"{self.supabase_url}/storage/v1/object/sign/{bucket}/{obj_path}"
            headers = {
                "apikey": self.service_key,
                "Authorization": f"Bearer {self.service_key}",
                "Content-Type": "application/json",
            }
            try:
                with httpx.Client(timeout=10.0) as client:
                    resp = client.post(url, json={"expiresIn": expires_in}, headers=headers)
                    if resp.status_code == 200:
                        signed_relative = resp.json().get("signedURL")
                        if signed_relative:
                            return f"{self.supabase_url}/storage/v1{signed_relative}"
            except Exception as e:
                logger.warning(f"Failed to generate signed URL: {e}")
        return None

    def create_signed_upload_url(self, bucket: str, path: str) -> Optional[Dict[str, str]]:
        """Generate a signed direct-upload URL for bypassing serverless payload limits (>4.5 MB)."""
        if not self.is_supabase_enabled:
            return None
        url = f"{self.supabase_url}/storage/v1/object/upload/sign/{bucket}/{path}"
        headers = {
            "apikey": self.service_key,
            "Authorization": f"Bearer {self.service_key}",
            "Content-Type": "application/json",
        }
        try:
            with httpx.Client(timeout=10.0) as client:
                resp = client.post(url, json={}, headers=headers)
                if resp.status_code == 200:
                    data = resp.json()
                    signed_rel = data.get("url") or data.get("signedURL")
                    token = data.get("token", "")
                    if signed_rel:
                        full_url = signed_rel if signed_rel.startswith("http") else f"{self.supabase_url}/storage/v1{signed_rel}"
                        return {
                            "upload_url": full_url,
                            "token": token,
                            "path": path,
                            "storage_path": f"supabase://{bucket}/{path}",
                        }
        except Exception as e:
            logger.warning(f"Failed to generate signed upload URL: {e}")
        return None

    def delete_file(self, storage_path: str) -> bool:
        """Deletes file from Supabase Storage or local disk."""
        if storage_path.startswith("supabase://") and self.is_supabase_enabled:
            parts = storage_path.replace("supabase://", "", 1).split("/", 1)
            bucket, obj_path = parts[0], parts[1]
            if self._supabase_client:
                try:
                    self._supabase_client.storage.from_(bucket).remove([obj_path])
                    return True
                except Exception as e:
                    logger.warning(f"Supabase SDK remove failed: {e}")

            url = f"{self.supabase_url}/storage/v1/object/{bucket}/{obj_path}"
            headers = {
                "apikey": self.service_key,
                "Authorization": f"Bearer {self.service_key}",
            }
            try:
                with httpx.Client(timeout=10.0) as client:
                    resp = client.delete(url, headers=headers)
                    return resp.status_code in (200, 204)
            except Exception as e:
                logger.warning(f"Failed to delete storage object: {e}")
                return False

        p = Path(storage_path)
        if p.is_file():
            p.unlink(missing_ok=True)
            return True
        return False


storage = StorageService()

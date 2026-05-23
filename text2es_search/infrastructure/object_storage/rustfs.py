from __future__ import annotations

from typing import Any, BinaryIO, cast

from domain.errors import ExternalServiceError, NotFoundError
from infrastructure.object_storage.base import ObjectStorage


class RustFSAdapter(ObjectStorage):
    """
    RustFS adapter based on S3-compatible API.

    RustFS deployments commonly expose S3 protocol endpoints, so this adapter
    uses boto3/botocore to provide object read/write for record objects.
    """

    def __init__(
        self,
        *,
        endpoint_url: str,
        bucket: str,
        region: str = "us-east-1",
        access_key: str | None = None,
        secret_key: str | None = None,
        session_token: str | None = None,
        verify_ssl: bool = True,
        addressing_style: str = "path",
        auto_create_bucket: bool = True,
        s3_client: Any | None = None,
    ) -> None:
        if not bucket.strip():
            raise ValueError("rustfs bucket must not be empty")
        self.bucket = bucket.strip()
        self.region = region.strip() or "us-east-1"

        if s3_client is None:
            s3_client = self._build_client(
                endpoint_url=endpoint_url,
                region=self.region,
                access_key=access_key,
                secret_key=secret_key,
                session_token=session_token,
                verify_ssl=verify_ssl,
                addressing_style=addressing_style,
            )
        self.client = s3_client

        if auto_create_bucket:
            self._ensure_bucket()

    def put_bytes(self, key: str, payload: bytes) -> None:
        object_key = self._normalize_key(key)
        try:
            self.client.put_object(Bucket=self.bucket, Key=object_key, Body=payload)
        except Exception as exc:  # noqa: BLE001
            raise ExternalServiceError(
                "Failed to write object to RustFS",
                details={"bucket": self.bucket, "key": object_key, "reason": str(exc)},
            ) from exc

    def get_bytes(self, key: str) -> bytes:
        object_key = self._normalize_key(key)
        try:
            result = self.client.get_object(Bucket=self.bucket, Key=object_key)
            body = result["Body"]
            return cast(bytes, body.read())
        except Exception as exc:  # noqa: BLE001
            if _is_not_found_error(exc):
                raise NotFoundError(
                    f"Object not found in RustFS: {object_key}",
                    details={"bucket": self.bucket, "key": object_key},
                ) from exc
            raise ExternalServiceError(
                "Failed to read object from RustFS",
                details={"bucket": self.bucket, "key": object_key, "reason": str(exc)},
            ) from exc

    def open_stream(self, key: str) -> BinaryIO:
        object_key = self._normalize_key(key)
        try:
            result = self.client.get_object(Bucket=self.bucket, Key=object_key)
            return cast(BinaryIO, result["Body"])
        except Exception as exc:  # noqa: BLE001
            if _is_not_found_error(exc):
                raise NotFoundError(
                    f"Object not found in RustFS: {object_key}",
                    details={"bucket": self.bucket, "key": object_key},
                ) from exc
            raise ExternalServiceError(
                "Failed to open object stream from RustFS",
                details={"bucket": self.bucket, "key": object_key, "reason": str(exc)},
            ) from exc

    def exists(self, key: str) -> bool:
        object_key = self._normalize_key(key)
        try:
            self.client.head_object(Bucket=self.bucket, Key=object_key)
            return True
        except Exception as exc:  # noqa: BLE001
            if _is_not_found_error(exc):
                return False
            raise ExternalServiceError(
                "Failed to check object existence in RustFS",
                details={"bucket": self.bucket, "key": object_key, "reason": str(exc)},
            ) from exc

    def delete_object(self, key: str) -> bool:
        object_key = self._normalize_key(key)
        try:
            if not self.exists(object_key):
                return False
            self.client.delete_object(Bucket=self.bucket, Key=object_key)
            return True
        except Exception as exc:  # noqa: BLE001
            raise ExternalServiceError(
                "Failed to delete RustFS object",
                details={"bucket": self.bucket, "key": object_key, "reason": str(exc)},
            ) from exc

    def delete_prefix(self, prefix: str) -> int:
        object_prefix = self._normalize_prefix(prefix)
        deleted = 0
        try:
            continuation_token: str | None = None
            while True:
                kwargs: dict[str, Any] = {
                    "Bucket": self.bucket,
                    "Prefix": object_prefix,
                    "MaxKeys": 1000,
                }
                if continuation_token:
                    kwargs["ContinuationToken"] = continuation_token
                result = self.client.list_objects_v2(**kwargs)
                objects = [{"Key": item["Key"]} for item in result.get("Contents", [])]
                if objects:
                    self.client.delete_objects(
                        Bucket=self.bucket,
                        Delete={"Objects": objects, "Quiet": True},
                    )
                    deleted += len(objects)
                if not result.get("IsTruncated"):
                    break
                continuation_token = result.get("NextContinuationToken")
            return deleted
        except Exception as exc:  # noqa: BLE001
            raise ExternalServiceError(
                "Failed to delete RustFS object prefix",
                details={"bucket": self.bucket, "prefix": object_prefix, "reason": str(exc)},
            ) from exc

    def _ensure_bucket(self) -> None:
        try:
            self.client.head_bucket(Bucket=self.bucket)
            return
        except Exception as exc:  # noqa: BLE001
            if not _is_not_found_error(exc):
                raise ExternalServiceError(
                    "Failed to validate RustFS bucket",
                    details={"bucket": self.bucket, "reason": str(exc)},
                ) from exc

        # Bucket does not exist -> create it.
        try:
            if self.region == "us-east-1":
                self.client.create_bucket(Bucket=self.bucket)
            else:
                self.client.create_bucket(
                    Bucket=self.bucket,
                    CreateBucketConfiguration={"LocationConstraint": self.region},
                )
        except Exception as exc:  # noqa: BLE001
            raise ExternalServiceError(
                "Failed to create RustFS bucket",
                details={"bucket": self.bucket, "region": self.region, "reason": str(exc)},
            ) from exc

    def _build_client(
        self,
        *,
        endpoint_url: str,
        region: str,
        access_key: str | None,
        secret_key: str | None,
        session_token: str | None,
        verify_ssl: bool,
        addressing_style: str,
    ) -> Any:
        try:
            import boto3
            from botocore.config import Config as BotoConfig
        except Exception as exc:  # noqa: BLE001
            raise ExternalServiceError(
                "boto3 is required for RustFSAdapter",
                details={"reason": str(exc)},
            ) from exc

        if (access_key and not secret_key) or (secret_key and not access_key):
            raise ExternalServiceError(
                "RustFS credentials must include both access key and secret key",
                details={},
            )

        client_kwargs: dict[str, Any] = {
            "service_name": "s3",
            "endpoint_url": endpoint_url,
            "region_name": region,
            "verify": verify_ssl,
            "config": BotoConfig(
                signature_version="s3v4",
                s3={"addressing_style": addressing_style},
                connect_timeout=8,
                read_timeout=60,
                retries={"max_attempts": 2, "mode": "standard"},
            ),
        }
        if access_key and secret_key:
            client_kwargs["aws_access_key_id"] = access_key
            client_kwargs["aws_secret_access_key"] = secret_key
        if session_token:
            client_kwargs["aws_session_token"] = session_token

        try:
            return boto3.client(**client_kwargs)
        except Exception as exc:  # noqa: BLE001
            raise ExternalServiceError(
                "Failed to initialize RustFS S3 client",
                details={"endpoint_url": endpoint_url, "reason": str(exc)},
            ) from exc

    @staticmethod
    def _normalize_key(key: str) -> str:
        object_key = key.strip().lstrip("/").replace("\\", "/")
        if not object_key:
            raise ValueError("Object key must not be empty")
        return object_key

    @staticmethod
    def _normalize_prefix(prefix: str) -> str:
        object_prefix = prefix.strip().lstrip("/").replace("\\", "/")
        if not object_prefix:
            raise ValueError("Object prefix must not be empty")
        return object_prefix


def _is_not_found_error(exc: Exception) -> bool:
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        code = str(((response.get("Error") or {}).get("Code") or "")).lower()
        status = (response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
        return code in {"404", "nosuchbucket", "nosuchkey", "notfound"} or status == 404
    message = str(exc).lower()
    return "not found" in message or "nosuchkey" in message or "404" in message

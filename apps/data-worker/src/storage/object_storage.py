"""Async facade for downloading original objects from MinIO/S3."""

from __future__ import annotations

import asyncio

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from core.config import Settings
from core.errors import ProcessingError


class ObjectStorage:
    def __init__(self, settings: Settings) -> None:
        access_key = settings.object_storage_access_key
        secret_key = settings.object_storage_secret_key
        if not access_key or not secret_key:
            raise ProcessingError(
                "download_failed", "Object storage credentials are not configured"
            )
        self.bucket = settings.object_storage_bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=settings.object_storage_endpoint_url,
            aws_access_key_id=access_key.get_secret_value(),
            aws_secret_access_key=secret_key.get_secret_value(),
            region_name=settings.object_storage_region,
            use_ssl=settings.object_storage_use_ssl,
            verify=settings.object_storage_tls_verify,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )

    async def download(self, object_key: str) -> bytes:
        try:
            response = await asyncio.to_thread(
                self.client.get_object, Bucket=self.bucket, Key=object_key
            )
            return await asyncio.to_thread(response["Body"].read)
        except (BotoCoreError, ClientError, KeyError) as error:
            raise ProcessingError(
                "download_failed", "Unable to download document object"
            ) from error

"""Provision temporary object and vector resources for API integration tests."""

from __future__ import annotations

import os

import boto3
import httpx
from botocore.exceptions import ClientError


def required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"{name} must be configured")
    return value


def ensure_bucket() -> None:
    bucket = required("TEST_OBJECT_STORAGE_BUCKET")
    client = boto3.client(
        "s3",
        endpoint_url=required("OBJECT_STORAGE_ENDPOINT_URL"),
        aws_access_key_id=required("OBJECT_STORAGE_ACCESS_KEY"),
        aws_secret_access_key=required("OBJECT_STORAGE_SECRET_KEY"),
        region_name=os.environ.get("OBJECT_STORAGE_REGION", "us-east-1"),
    )
    try:
        client.head_bucket(Bucket=bucket)
    except ClientError as error:
        code = str(error.response.get("Error", {}).get("Code", ""))
        if code not in {"404", "NoSuchBucket"}:
            raise
        client.create_bucket(Bucket=bucket)


def ensure_qdrant_collection() -> None:
    collection = required("TEST_QDRANT_COLLECTION_NAME")
    base_url = required("QDRANT_URL").rstrip("/")
    with httpx.Client(timeout=10) as client:
        existing = client.get(f"{base_url}/collections/{collection}")
        if existing.status_code == 200:
            return
        if existing.status_code != 404:
            existing.raise_for_status()
        created = client.put(
            f"{base_url}/collections/{collection}",
            json={"vectors": {"size": 1024, "distance": "Cosine"}},
        )
        created.raise_for_status()


if __name__ == "__main__":
    ensure_bucket()
    ensure_qdrant_collection()

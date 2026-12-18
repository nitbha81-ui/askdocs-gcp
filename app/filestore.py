"""
filestore.py - keep the original uploaded files
===============================================
  * LocalFiles  a folder on disk (local runs)
  * GcsFiles    a Cloud Storage bucket: the original PDF stays available for
                re-indexing with a better chunker or a new embedding model later.
"""

import os
import re


def safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename(name))[:120] or "file"


class LocalFiles:
    def __init__(self, folder: str):
        self.folder = folder
        self.name = f"local folder ({folder})"
        os.makedirs(folder, exist_ok=True)

    def save(self, doc_id: str, filename: str, data: bytes, content_type: str) -> str:
        path = os.path.join(self.folder, f"{doc_id}-{safe_name(filename)}")
        with open(path, "wb") as f:
            f.write(data)
        return "file://" + path

    def delete(self, uri: str) -> None:
        if uri and uri.startswith("file://") and os.path.exists(uri[7:]):
            os.remove(uri[7:])


class GcsFiles:
    def __init__(self, bucket: str, client=None):
        if not bucket:
            raise RuntimeError("FILE_STORE=gcs needs GCS_BUCKET.")
        if client is None:
            from google.cloud import storage

            client = storage.Client()
        self.bucket = client.bucket(bucket)
        self.name = f"Cloud Storage (gs://{bucket})"

    def save(self, doc_id: str, filename: str, data: bytes, content_type: str) -> str:
        blob = self.bucket.blob(f"uploads/{doc_id}/{safe_name(filename)}")
        blob.upload_from_string(data, content_type=content_type)
        return f"gs://{self.bucket.name}/{blob.name}"

    def delete(self, uri: str) -> None:
        prefix = f"gs://{self.bucket.name}/"
        if uri and uri.startswith(prefix):
            blob = self.bucket.blob(uri[len(prefix):])
            if blob.exists():
                blob.delete()


def make_filestore():
    from app import config

    if config.FILE_STORE == "gcs":
        return GcsFiles(config.GCS_BUCKET)
    if config.FILE_STORE == "local":
        return LocalFiles(config.LOCAL_FILES_DIR)
    raise RuntimeError(f"Unknown FILE_STORE={config.FILE_STORE!r}. Use local or gcs.")

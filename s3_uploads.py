"""Safe user uploads for Flask, stored in a private Amazon S3 bucket.

    from s3_uploads import S3Uploads, get_storage, UploadRejected

    S3Uploads(app)                                     # reads S3_* / AWS_* config

    @app.post("/art")
    @login_required
    def upload_art():
        try:
            f = get_storage().save(request.files["file"], folder=str(current_user_id()))
        except UploadRejected as e:
            return {"error": e.message}, e.status
        db.save_art(user_id, key=f.key, type=f.content_type, w=f.width, h=f.height, sha256=f.sha256)
        return {"key": f.key}, 201

    get_storage().url(key)          # presigned GET, valid 5 minutes by default
    get_storage().delete(key)

What every save does:
  1. Reads at most max_bytes + 1 bytes (bigger is rejected without reading it all).
  2. Detects the real type from the file's first bytes (magic bytes). The filename, extension
     and the browser's Content-Type are ignored, so "evil.php" renamed "cat.png" is refused.
  3. Images are decoded and re-encoded with Pillow: checks pixel count (decompression bombs),
     fixes EXIF rotation, strips metadata (GPS, camera serials), keeps the colour profile,
     optionally downsizes, and writes a fresh file. Anything that doesn't decode is refused.
  4. Stores under a random key (prefix/folder/<32 hex>.<ext>); the user's filename is never used.
  5. Returns a StoredFile (key, content_type, size, sha256, width, height) for your database.

Backends (S3_BACKEND): "s3" (production), "local" (a folder on disk, for development, with
expiring signed links served by Flask) and "memory" (tests). All share the same interface, so a
storage layer written against it can switch between them with one config var.
"""
from __future__ import annotations

import hashlib
import io
import logging
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, Iterable

log = logging.getLogger(__name__)

# ---- types ---------------------------------------------------------------------------------------
# kind -> (mime, extension, is_image)
TYPES: dict[str, tuple[str, str, bool]] = {
    "png": ("image/png", "png", True),
    "jpeg": ("image/jpeg", "jpg", True),
    "webp": ("image/webp", "webp", True),
    "gif": ("image/gif", "gif", True),
    "pdf": ("application/pdf", "pdf", False),
}
MIME_TO_KIND = {mime: kind for kind, (mime, _, _) in TYPES.items()}
EXT_TO_KIND = {ext: kind for kind, (_, ext, _) in TYPES.items()}
PIL_FORMAT = {"png": "PNG", "jpeg": "JPEG", "webp": "WEBP", "gif": "GIF"}

DEFAULTS: dict[str, Any] = {
    "S3_BACKEND": "s3",
    "S3_BUCKET": "",
    "AWS_REGION": "",
    "S3_ENDPOINT_URL": "",
    "S3_PREFIX": "uploads",
    "S3_MAX_BYTES": 10 * 1024 * 1024,
    "S3_ALLOWED_TYPES": "png,jpeg,webp",
    "S3_IMAGE_MAX_SIDE": 6000,
    "S3_IMAGE_MAX_PIXELS": 50_000_000,
    "S3_REENCODE": True,
    "S3_URL_EXPIRES": 300,
    "S3_SSE": "",
    "S3_LOCAL_DIR": "",
}
MAX_PRESIGN_SECONDS = 7 * 24 * 3600  # SigV4 hard limit
TOKEN_RE = r"[a-f0-9]{32}"
FOLDER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
PREFIX_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}(?:/[a-z0-9][a-z0-9_-]{0,62}){0,3}$")
INCOMING = "_incoming"
CHECK = "_setup-check"


class UploadRejected(ValueError):
    """The file is not acceptable. `message` is safe to show the user; `status` is the HTTP code."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


class StorageNotConfigured(RuntimeError):
    """S3_BUCKET / region / backend missing or invalid."""


class StorageError(RuntimeError):
    """The storage backend failed (network, permissions, missing object). Message has no secrets."""


@dataclass(frozen=True)
class StoredFile:
    key: str
    content_type: str
    size: int
    sha256: str
    width: int | None = None
    height: int | None = None

    @property
    def is_image(self) -> bool:
        return self.content_type.startswith("image/")


# ---- validation (pure functions, usable without Flask or AWS) ------------------------------------
def sniff(data: bytes) -> str | None:
    """Real file type from its first bytes, or None if it's none of TYPES."""
    head = data[:16]
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head.startswith(b"%PDF-"):
        return "pdf"
    return None


def parse_types(value: str | Iterable[str]) -> frozenset[str]:
    items = value.split(",") if isinstance(value, str) else list(value)
    kinds = set()
    for raw in items:
        item = raw.strip().lower()
        if not item:
            continue
        kind = item if item in TYPES else EXT_TO_KIND.get(item) or MIME_TO_KIND.get(item)
        if item == "jpg":
            kind = "jpeg"
        if not kind:
            raise StorageNotConfigured(
                f"S3_ALLOWED_TYPES: unknown type {item!r}; choose from {', '.join(TYPES)} "
                "(SVG, HTML and office files are deliberately not supported)")
        kinds.add(kind)
    if not kinds:
        raise StorageNotConfigured("S3_ALLOWED_TYPES is empty")
    return frozenset(kinds)


def describe(kinds: Iterable[str]) -> str:
    names = sorted({k.upper() if k != "jpeg" else "JPG" for k in kinds})
    return ", ".join(names[:-1]) + (" or " if len(names) > 1 else "") + names[-1]


def read_limited(source: Any, max_bytes: int) -> bytes:
    """bytes / file-like / werkzeug FileStorage -> bytes, reading at most max_bytes + 1."""
    if isinstance(source, (bytes, bytearray, memoryview)):
        data = bytes(source)
    else:
        stream: IO[bytes] = getattr(source, "stream", source)
        if not hasattr(stream, "read"):
            raise TypeError("save() takes bytes, a file object or request.files[...]")
        data = stream.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise UploadRejected("too_large", f"File is too large (max {human_bytes(max_bytes)}).", 413)
    if not data:
        raise UploadRejected("empty", "The file is empty.")
    return data


def human_bytes(n: int) -> str:
    if n < 1024:
        return f"{n} bytes"
    if n < 1024 ** 2:
        return f"{n / 1024:.0f} KB"
    return f"{n / 1024 ** 2:.0f} MB" if n % (1024 ** 2) == 0 else f"{n / 1024 ** 2:.1f} MB"


def reencode_image(data: bytes, kind: str, *, max_side: int, max_pixels: int,
                   reencode: bool = True) -> tuple[bytes, str, int, int]:
    """Decode, check and rewrite an image. Returns (bytes, kind, width, height).

    GIFs (often animated) become a PNG of the first frame. With reencode=False the original
    bytes are kept after the decode check (metadata is then NOT stripped)."""
    from PIL import Image, ImageOps

    try:
        with Image.open(io.BytesIO(data)) as im:
            if im.format != PIL_FORMAT[kind]:
                raise UploadRejected("corrupt", "The file's contents don't match its type.")
            width, height = im.size
            if width < 1 or height < 1 or width * height > max_pixels:
                raise UploadRejected("too_many_pixels",
                                     f"Image is too large ({width}x{height}); max {max_pixels // 1_000_000} megapixels.")
            if not reencode:
                im.load()
                return data, kind, width, height
            im.seek(0)
            icc = im.info.get("icc_profile")
            frame = ImageOps.exif_transpose(im)  # applies rotation, returns a copy without EXIF
            frame.load()
    except UploadRejected:
        raise
    except (Image.DecompressionBombError, OSError, SyntaxError, ValueError, EOFError) as e:
        raise UploadRejected("corrupt", "The image is damaged or not a real image.") from e

    out_kind = "png" if kind == "gif" else kind
    has_alpha = frame.mode in ("RGBA", "LA", "PA") or "transparency" in frame.info
    if out_kind == "jpeg":
        frame = frame.convert("RGB")
    else:
        frame = frame.convert("RGBA" if has_alpha else "RGB")
    if max(frame.size) > max_side:
        frame.thumbnail((max_side, max_side), Image.LANCZOS)
    buf = io.BytesIO()
    opts: dict[str, Any] = {"icc_profile": icc} if icc else {}
    if out_kind == "jpeg":
        frame.save(buf, "JPEG", quality=92, optimize=True, **opts)
    elif out_kind == "webp":
        frame.save(buf, "WEBP", quality=92, method=4, **opts)
    else:
        frame.save(buf, "PNG", **opts)
    return buf.getvalue(), out_kind, frame.size[0], frame.size[1]


def validate(data: bytes, *, allowed: frozenset[str], max_side: int, max_pixels: int,
             reencode: bool = True) -> tuple[bytes, str, int | None, int | None]:
    """Magic-byte type check + image re-encode. Returns (bytes_to_store, kind, width, height)."""
    kind = sniff(data)
    if kind is None or kind not in allowed:
        raise UploadRejected("type_not_allowed", f"Unsupported file type. Upload a {describe(allowed)} file.", 415)
    if TYPES[kind][2]:
        return reencode_image(data, kind, max_side=max_side, max_pixels=max_pixels, reencode=reencode)
    if kind == "pdf" and b"%%EOF" not in data[-2048:]:
        raise UploadRejected("corrupt", "The PDF is incomplete or damaged.")
    return data, kind, None, None


# ---- settings -------------------------------------------------------------------------------------
def _truthy(v: Any) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Settings:
    backend: str = "s3"
    bucket: str = ""
    region: str = ""
    endpoint_url: str = ""
    prefix: str = "uploads"
    max_bytes: int = DEFAULTS["S3_MAX_BYTES"]
    allowed: frozenset[str] = field(default_factory=lambda: parse_types(DEFAULTS["S3_ALLOWED_TYPES"]))
    max_side: int = DEFAULTS["S3_IMAGE_MAX_SIDE"]
    max_pixels: int = DEFAULTS["S3_IMAGE_MAX_PIXELS"]
    reencode: bool = True
    url_expires: int = DEFAULTS["S3_URL_EXPIRES"]
    sse: str = ""
    local_dir: str = ""
    access_key_id: str = ""      # only when given in app.config; normally boto3 reads the env itself
    secret_access_key: str = ""

    @classmethod
    def load(cls, config: dict | None = None, overrides: dict | None = None) -> "Settings":
        """app.config wins over the environment; overrides (constructor kwargs) win over both."""
        config = config or {}
        overrides = {k.upper(): v for k, v in (overrides or {}).items()}

        def get(name: str, default: Any = None) -> Any:
            for source in (overrides, config):
                if source.get(name) not in (None, ""):
                    return source[name]
            env = os.environ.get(name)
            return env if env not in (None, "") else (DEFAULTS.get(name, default) if default is None else default)

        def integer(name: str, lo: int, hi: int) -> int:
            raw = get(name)
            try:
                value = int(str(raw).replace("_", ""))
            except ValueError:
                raise StorageNotConfigured(f"{name} must be a whole number, got {raw!r}") from None
            if not lo <= value <= hi:
                raise StorageNotConfigured(f"{name} must be between {lo} and {hi}, got {value}")
            return value

        backend = str(get("S3_BACKEND")).strip().lower()
        if backend not in ("s3", "local", "memory"):
            raise StorageNotConfigured(f"S3_BACKEND must be s3, local or memory, got {backend!r}")
        prefix = str(get("S3_PREFIX")).strip().strip("/")
        if not PREFIX_RE.match(prefix):
            raise StorageNotConfigured("S3_PREFIX must be lowercase letters, digits, - or _ (e.g. 'uploads')")
        region = str(get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION", "")).strip()
        sse = str(get("S3_SSE")).strip()
        if sse not in ("", "AES256", "aws:kms"):
            raise StorageNotConfigured("S3_SSE must be empty (bucket default), AES256 or aws:kms")
        return cls(
            backend=backend,
            bucket=str(get("S3_BUCKET")).strip(),
            region=region,
            endpoint_url=str(get("S3_ENDPOINT_URL")).strip().rstrip("/"),
            prefix=prefix,
            max_bytes=integer("S3_MAX_BYTES", 1, 5 * 1024 ** 3),
            allowed=parse_types(get("S3_ALLOWED_TYPES")),
            max_side=integer("S3_IMAGE_MAX_SIDE", 16, 30000),
            max_pixels=integer("S3_IMAGE_MAX_PIXELS", 256, 400_000_000),
            reencode=_truthy(get("S3_REENCODE")),
            url_expires=integer("S3_URL_EXPIRES", 1, MAX_PRESIGN_SECONDS),
            sse=sse,
            local_dir=str(get("S3_LOCAL_DIR")).strip(),
            access_key_id=str(config.get("AWS_ACCESS_KEY_ID") or overrides.get("AWS_ACCESS_KEY_ID") or ""),
            secret_access_key=str(config.get("AWS_SECRET_ACCESS_KEY") or overrides.get("AWS_SECRET_ACCESS_KEY") or ""),
        )


# ---- storage backends -----------------------------------------------------------------------------
class Storage:
    """Interface shared by all backends. Subclasses implement _put/_get/_delete/_url."""

    def __init__(self, settings: Settings):
        self.settings = settings
        p = re.escape(settings.prefix)
        exts = "|".join(sorted({ext for _, ext, _ in TYPES.values()}))
        self._key_re = re.compile(rf"^{p}/(?:[A-Za-z0-9][A-Za-z0-9_-]{{0,63}}/)?{TOKEN_RE}\.(?:{exts})$")
        self._incoming_re = re.compile(rf"^{p}/{INCOMING}/{TOKEN_RE}$")

    # -- public API --
    @property
    def prefix(self) -> str:
        return self.settings.prefix

    def save(self, source: Any, *, folder: str | None = None, allowed: Iterable[str] | str | None = None,
             max_bytes: int | None = None, max_side: int | None = None, reencode: bool | None = None) -> StoredFile:
        """Validate, clean and store one upload. Raises UploadRejected (show e.message, return e.status)."""
        s = self.settings
        kinds = parse_types(allowed) if allowed is not None else s.allowed
        data = read_limited(source, max_bytes or s.max_bytes)
        body, kind, w, h = validate(data, allowed=kinds, max_side=max_side or s.max_side,
                                    max_pixels=s.max_pixels, reencode=s.reencode if reencode is None else reencode)
        mime, ext, _ = TYPES[kind]
        key = self.new_key(ext, folder)
        self._put(key, body, mime)
        return StoredFile(key=key, content_type=mime, size=len(body), sha256=hashlib.sha256(body).hexdigest(),
                          width=w, height=h)

    def new_key(self, ext: str, folder: str | None = None) -> str:
        if folder is not None:
            folder = str(folder)
            if not FOLDER_RE.match(folder):
                raise ValueError("folder must be 1-64 letters, digits, - or _ (e.g. a user id), not starting with _ or -")
        middle = f"{folder}/" if folder else ""
        return f"{self.prefix}/{middle}{secrets.token_hex(16)}.{ext}"

    def check_key(self, key: str) -> str:
        """Refuse anything that isn't a key this module made (no '../', no other prefixes)."""
        if not isinstance(key, str) or not self._key_re.match(key):
            raise ValueError("not a valid upload key")
        return key

    def read(self, key: str) -> bytes:
        return self._get(self.check_key(key))

    def delete(self, key: str) -> None:
        """Delete one object. Deleting something already gone is not an error."""
        self._delete(self.check_key(key))

    def delete_many(self, keys: Iterable[str]) -> int:
        n = 0
        for key in keys:
            self.delete(key)
            n += 1
        return n

    def exists(self, key: str) -> bool:
        return self._exists(self.check_key(key))

    def url(self, key: str, *, expires: int | None = None, download_name: str | None = None) -> str:
        """Short-lived link to view (or, with download_name, download) a private file."""
        key = self.check_key(key)
        expires = int(expires or self.settings.url_expires)
        if not 1 <= expires <= MAX_PRESIGN_SECONDS:
            raise ValueError("expires must be between 1 second and 7 days")
        return self._url(key, expires, content_disposition(key, download_name))

    def presigned_post(self, content_type: str, *, max_bytes: int | None = None,
                       expires: int = 300) -> dict:
        """For direct browser-to-S3 uploads (S3 backend only). Returns {"url", "fields", "key"}."""
        raise NotImplementedError(f"direct uploads need S3_BACKEND=s3 (this is {self.settings.backend})")

    def finalize_direct_upload(self, incoming_key: str, *, folder: str | None = None,
                               allowed: Iterable[str] | str | None = None) -> StoredFile:
        """After a direct upload: validate + re-encode the incoming object, store it under a
        normal key and delete the incoming one (also when it's rejected)."""
        if not isinstance(incoming_key, str) or not self._incoming_re.match(incoming_key):
            raise ValueError("not a valid incoming key")
        try:
            data = self._get(incoming_key, limit=self.settings.max_bytes + 1)
            return self.save(data, folder=folder, allowed=allowed)
        finally:
            self._delete(incoming_key)

    # -- backend hooks --
    def _put(self, key: str, body: bytes, content_type: str) -> None: raise NotImplementedError
    def _get(self, key: str, limit: int | None = None) -> bytes: raise NotImplementedError
    def _delete(self, key: str) -> None: raise NotImplementedError
    def _exists(self, key: str) -> bool: raise NotImplementedError
    def _url(self, key: str, expires: int, disposition: str) -> str: raise NotImplementedError


def content_disposition(key: str, download_name: str | None) -> str:
    ext = key.rsplit(".", 1)[-1]
    if download_name is None:
        return "inline" if EXT_TO_KIND.get(ext) in ("png", "jpeg", "webp", "gif") else "attachment"
    safe = re.sub(r"[^A-Za-z0-9._ -]", "_", download_name).strip(" .")[:100] or "file"
    if not safe.lower().endswith("." + ext):
        safe = f"{safe}.{ext}"
    return f'attachment; filename="{safe}"'


class S3Storage(Storage):
    def __init__(self, settings: Settings, client: Any = None):
        super().__init__(settings)
        if not settings.bucket:
            raise StorageNotConfigured("S3_BUCKET is not set")
        if not settings.region and not settings.endpoint_url:
            raise StorageNotConfigured("AWS_REGION is not set (e.g. us-east-1); presigned links need the bucket's region")
        self._client = client or self._make_client()

    def _make_client(self) -> Any:
        import boto3
        from botocore.config import Config

        kwargs: dict[str, Any] = {
            "region_name": self.settings.region or None,
            "endpoint_url": self.settings.endpoint_url or None,
            "config": Config(
                signature_version="s3v4",
                s3={"addressing_style": "virtual" if not self.settings.endpoint_url else "auto"},
                connect_timeout=5, read_timeout=30,
                retries={"max_attempts": 3, "mode": "standard"},
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        }
        if self.settings.access_key_id and self.settings.secret_access_key:
            kwargs["aws_access_key_id"] = self.settings.access_key_id
            kwargs["aws_secret_access_key"] = self.settings.secret_access_key
        return boto3.client("s3", **kwargs)

    @property
    def client(self) -> Any:
        return self._client

    def _call(self, what: str, fn: Any, **kwargs: Any) -> Any:
        try:
            return fn(Bucket=self.settings.bucket, **kwargs)
        except Exception as e:  # botocore errors; keep the code, never the request/credentials
            code = getattr(e, "response", {}).get("Error", {}).get("Code") or type(e).__name__
            raise StorageError(f"S3 {what} failed: {code}") from e

    def _put(self, key: str, body: bytes, content_type: str) -> None:
        extra: dict[str, Any] = {"ServerSideEncryption": self.settings.sse} if self.settings.sse else {}
        self._call("upload", self._client.put_object, Key=key, Body=body, ContentType=content_type,
                   ContentLength=len(body), CacheControl="private, max-age=86400", **extra)

    def _get(self, key: str, limit: int | None = None) -> bytes:
        kwargs: dict[str, Any] = {"Range": f"bytes=0-{limit - 1}"} if limit else {}
        resp = self._call("download", self._client.get_object, Key=key, **kwargs)
        body = resp["Body"]
        try:
            return body.read()
        finally:
            body.close()

    def _delete(self, key: str) -> None:
        self._call("delete", self._client.delete_object, Key=key)

    def _exists(self, key: str) -> bool:
        try:
            self._client.head_object(Bucket=self.settings.bucket, Key=key)
            return True
        except Exception as e:
            code = str(getattr(e, "response", {}).get("Error", {}).get("Code", ""))
            if code in ("404", "NoSuchKey", "NotFound"):
                return False
            raise StorageError(f"S3 exists check failed: {code or type(e).__name__}") from e

    def _url(self, key: str, expires: int, disposition: str) -> str:
        return self._client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.settings.bucket, "Key": key, "ResponseContentDisposition": disposition},
            ExpiresIn=expires,
        )

    def presigned_post(self, content_type: str, *, max_bytes: int | None = None, expires: int = 300) -> dict:
        kind = MIME_TO_KIND.get(content_type)
        if kind not in self.settings.allowed:
            raise UploadRejected("type_not_allowed",
                                 f"Unsupported file type. Upload a {describe(self.settings.allowed)} file.", 415)
        limit = min(max_bytes or self.settings.max_bytes, self.settings.max_bytes)
        key = f"{self.prefix}/{INCOMING}/{secrets.token_hex(16)}"
        fields: dict[str, str] = {"Content-Type": content_type}
        conditions: list[Any] = [["content-length-range", 1, limit], {"Content-Type": content_type}]
        if self.settings.sse:
            fields["x-amz-server-side-encryption"] = self.settings.sse
            conditions.append({"x-amz-server-side-encryption": self.settings.sse})
        post = self._client.generate_presigned_post(Bucket=self.settings.bucket, Key=key, Fields=fields,
                                                    Conditions=conditions, ExpiresIn=expires)
        return {"url": post["url"], "fields": post["fields"], "key": key, "max_bytes": limit}


class LocalStorage(Storage):
    """Files in a folder on disk; url() gives an expiring signed link served by the Flask app.
    For development only: Heroku's disk is wiped on every deploy and restart."""

    def __init__(self, settings: Settings, root: str | Path, secret_key: str | bytes | None = None):
        super().__init__(settings)
        self.root = Path(root).resolve()
        self.secret_key = secret_key

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root not in path.parents:
            raise ValueError("not a valid upload key")
        return path

    def _put(self, key: str, body: bytes, content_type: str) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(body)
        tmp.replace(path)

    def _get(self, key: str, limit: int | None = None) -> bytes:
        try:
            with open(self._path(key), "rb") as fh:
                return fh.read(limit) if limit else fh.read()
        except FileNotFoundError as e:
            raise StorageError("local download failed: NoSuchKey") from e

    def _delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def _exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def _serializer(self) -> Any:
        from itsdangerous import URLSafeTimedSerializer
        secret = self.secret_key
        if not secret:
            from flask import current_app
            secret = current_app.secret_key
        if not secret:
            raise StorageNotConfigured("LocalStorage links need app.secret_key (SECRET_KEY)")
        return URLSafeTimedSerializer(secret, salt="s3-uploads-local")

    def _url(self, key: str, expires: int, disposition: str) -> str:
        from flask import url_for
        token = self._serializer().dumps({"k": key, "e": expires, "d": disposition})
        return url_for("s3_uploads_local.file", token=token)

    def resolve_token(self, token: str) -> tuple[str, str] | None:
        from itsdangerous import BadSignature
        try:
            data, signed_at = self._serializer().loads(token, return_timestamp=True)
        except BadSignature:
            return None
        if time.time() - signed_at.timestamp() > int(data["e"]):
            return None
        key = data["k"]
        if not self._key_re.match(key) or not self._exists(key):
            return None
        return key, data["d"]


class MemoryStorage(Storage):
    """In-process dict, for tests. url() returns memory://<key>?expires=N."""

    def __init__(self, settings: Settings | None = None):
        super().__init__(settings or Settings(backend="memory"))
        self.objects: dict[str, tuple[bytes, str]] = {}

    def _put(self, key: str, body: bytes, content_type: str) -> None:
        self.objects[key] = (body, content_type)

    def _get(self, key: str, limit: int | None = None) -> bytes:
        if key not in self.objects:
            raise StorageError("memory download failed: NoSuchKey")
        body = self.objects[key][0]
        return body[:limit] if limit else body

    def _delete(self, key: str) -> None:
        self.objects.pop(key, None)

    def _exists(self, key: str) -> bool:
        return key in self.objects

    def _url(self, key: str, expires: int, disposition: str) -> str:
        return f"memory://{key}?expires={expires}"


def make_storage(settings: Settings, *, instance_path: str | None = None, secret_key: Any = None,
                 client: Any = None) -> Storage:
    if settings.backend == "memory":
        return MemoryStorage(settings)
    if settings.backend == "local":
        root = settings.local_dir or os.path.join(instance_path or os.getcwd(), "uploads")
        return LocalStorage(settings, root, secret_key)
    return S3Storage(settings, client=client)


# ---- Flask extension ------------------------------------------------------------------------------
class S3Uploads:
    """S3Uploads(app) or S3Uploads() + init_app(app). Keyword args override config, e.g.
    S3Uploads(app, s3_backend="memory") in tests."""

    def __init__(self, app: Any = None, *, client: Any = None, **overrides: Any):
        self.client = client
        self.overrides = overrides
        if app is not None:
            self.init_app(app)

    def init_app(self, app: Any) -> None:
        settings = Settings.load(app.config, self.overrides)
        storage: Storage | None
        try:
            storage = make_storage(settings, instance_path=app.instance_path, client=self.client)
        except StorageNotConfigured as e:
            if settings.backend != "s3":
                raise
            log.warning("s3_uploads: %s. Uploads will fail until it is configured "
                        "(or set S3_BACKEND=local for development).", e)
            storage = None
        app.extensions["s3_uploads"] = storage
        # Reject oversized request bodies before they are read (multipart overhead allowance).
        if app.config.get("MAX_CONTENT_LENGTH") is None:
            app.config["MAX_CONTENT_LENGTH"] = settings.max_bytes + 1024 * 1024
        if isinstance(storage, LocalStorage):
            app.register_blueprint(_local_blueprint())
            if os.environ.get("DYNO"):
                log.warning("s3_uploads: S3_BACKEND=local on Heroku; files vanish on every restart")

        def upload_url(key: str | None, **kw: Any) -> str:
            return get_storage().url(key, **kw) if key else ""

        app.add_template_global(upload_url, "upload_url")
        app.add_template_global(uploads_configured, "uploads_configured")


def uploads_configured() -> bool:
    """True when S3Uploads(app) found a usable backend. Works in views, CLI commands and templates,
    so an app can fall back to another store (e.g. Postgres) until the AWS steps are done."""
    from flask import current_app
    from homecare import play_review
    key = "eca_play_review_storage" if play_review.active() else "s3_uploads"
    return current_app.extensions.get(key) is not None


def redirect_to_upload(key: str, *, expires: int | None = None, download_name: str | None = None) -> Any:
    """302 to a fresh presigned link, marked no-store so browsers never reuse an expired URL.
    Check the current user may see `key` before calling this."""
    from flask import redirect
    resp = redirect(get_storage().url(key, expires=expires, download_name=download_name), code=302)
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


def get_storage() -> Storage:
    from flask import current_app
    from homecare import play_review
    key = "eca_play_review_storage" if play_review.active() else "s3_uploads"
    storage = current_app.extensions.get(key)
    if storage is None:
        if "s3_uploads" not in current_app.extensions:
            raise StorageNotConfigured("S3Uploads(app) was never called")
        raise StorageNotConfigured("uploads are not configured: set S3_BUCKET and AWS_REGION (see SKILL.md)")
    return storage


def _local_blueprint() -> Any:
    from flask import Blueprint, abort, send_file

    bp = Blueprint("s3_uploads_local", __name__)

    @bp.get("/_uploads/<token>")
    def file(token: str) -> Any:
        storage = get_storage()
        assert isinstance(storage, LocalStorage)
        found = storage.resolve_token(token)
        if not found:
            abort(404)
        key, disposition = found
        mime = TYPES[EXT_TO_KIND[key.rsplit(".", 1)[-1]]][0]
        resp = send_file(storage._path(key), mimetype=mime, max_age=0)
        resp.headers["Content-Disposition"] = disposition
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Cache-Control"] = "private, no-store"
        return resp

    return bp


__all__ = [
    "S3Uploads", "get_storage", "uploads_configured", "redirect_to_upload", "Storage", "S3Storage", "LocalStorage", "MemoryStorage", "StoredFile",
    "Settings", "UploadRejected", "StorageNotConfigured", "StorageError", "sniff", "validate",
    "reencode_image", "make_storage", "TYPES",
]

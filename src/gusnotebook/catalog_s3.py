"""S3 sources for the catalog. All operations stay under one bucket prefix."""

from contextlib import closing, contextmanager
import csv
import io
from pathlib import PurePosixPath
import re
from urllib.parse import urlsplit

from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError, ProfileNotFound


class StorageError(ValueError):
    pass


def remote(source):
    return source.get("kind") == "s3"


def _field(data, name):
    value = data.get(name, "")
    if not isinstance(value, str) or len(value) > 1024 or any(ord(c) < 32 for c in value):
        raise StorageError("Invalid S3 settings.")
    return value.strip()


def _visible(path):
    return all(part and not part.startswith(".") for part in path.split("/")) and "\0" not in path


def settings(data):
    uri = _field(data, "path").rstrip("/")
    bucket, _, prefix = uri[5:].partition("/")
    if (not uri.startswith("s3://") or not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket)
            or ".." in bucket or (prefix and not _visible(prefix)) or "?" in uri or "#" in uri):
        raise StorageError("Use s3://bucket or s3://bucket/folder for the location.")
    region, profile, endpoint = (_field(data, k) for k in ("region", "profile", "endpoint"))
    if region and not re.fullmatch("[a-z0-9-]{1,64}", region):
        raise StorageError("Check the region name.")
    if endpoint:
        if not profile:
            raise StorageError("Select a dedicated AWS profile for this endpoint.")
        try:
            url = urlsplit(endpoint)
            valid = (url.hostname and not url.username and not url.password and "@" not in url.netloc
                     and url.path in ("", "/") and not url.query and not url.fragment
                     and re.fullmatch(r"[a-zA-Z0-9.\-:\[\]]+", url.netloc) and url.port != 0
                     and (url.scheme == "https" or
                          (url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1"))))
        except ValueError:
            valid = False
        if not valid:
            raise StorageError("Use a trusted HTTPS endpoint without a path or credentials. Localhost can use HTTP.")
    return dict(kind="s3", path=uri, region=region, profile=profile, endpoint=endpoint.rstrip("/"))


@contextmanager
def _errors():
    """Do not return SDK error bodies, signed requests or credentials to the UI."""
    try:
        yield
    except (ProfileNotFound, NoCredentialsError):
        raise StorageError("No AWS credentials found. Select a profile configured on this computer.") from None
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if code in ("ExpiredToken", "InvalidToken", "InvalidAccessKeyId", "SignatureDoesNotMatch"):
            message = "Check the AWS profile and region. Renew your sign-in if it expired."
        elif status == 403:
            message = "S3 denied this operation. Check the profile and permissions for this prefix."
        elif status == 404:
            message = "S3 bucket or object not found."
        elif status in (409, 412):
            message = "The destination already exists or the object changed. Refresh and try again."
        else:
            message = "S3 could not complete this request. Check the bucket, region and endpoint."
        raise StorageError(message) from None
    except BotoCoreError:
        raise StorageError("Cannot connect to S3. Check the endpoint, network and AWS sign-in.") from None


def profiles():
    import boto3
    with _errors():
        return sorted(boto3.Session().available_profiles)


@contextmanager
def _client(source):
    import boto3
    with _errors():
        session = boto3.Session(profile_name=source["profile"] or None)
        config = Config(connect_timeout=5, read_timeout=45, retries={"total_max_attempts": 2},
                        ignore_configured_endpoint_urls=True, request_checksum_calculation="when_required",
                        s3={"addressing_style": "path" if source["endpoint"] else "auto"})
        with closing(session.client("s3", region_name=source["region"] or None,
                                    endpoint_url=source["endpoint"] or None, config=config)) as client:
            yield client


def location(source, relative):
    bucket, _, prefix = source["path"][5:].partition("/")
    name = relative.as_posix() if relative.parts else ""
    return dict(Bucket=bucket, Key="/".join(filter(None, (prefix, name))))


def _listing(source, relative):
    target = location(source, relative)
    return dict(Bucket=target["Bucket"], Prefix=target["Key"] + "/" if target["Key"] else "")


def check(source):
    # Listing the exact prefix also works for roles denied HeadBucket.
    with _client(source) as client:
        client.list_objects_v2(**_listing(source, PurePosixPath()), Delimiter="/", MaxKeys=1)


def _entries(source, page, prefix):
    base = _listing(source, PurePosixPath())["Prefix"]
    for folder, entries in ((True, page.get("CommonPrefixes", [])), (False, page.get("Contents", []))):
        for entry in entries:
            key = entry["Prefix"] if folder else entry["Key"]
            if not key.startswith(prefix):
                continue
            path = key[len(base):]
            if folder:
                path = path.removesuffix("/")
            if not _visible(path):
                continue
            yield dict(source=source["id"], path=path, name=path.rsplit("/", 1)[-1], folder=folder,
                       size=None if folder else entry["Size"],
                       modified=None if folder else entry["LastModified"].timestamp())


def browse(source, relative, limit, cursor=""):
    params = _listing(source, relative)
    if cursor:
        params["ContinuationToken"] = cursor
    with _client(source) as client:
        page = client.list_objects_v2(**params, Delimiter="/", MaxKeys=limit)
    items = list(_entries(source, page, params["Prefix"]))
    token = page.get("NextContinuationToken", "")
    return dict(items=items, cursor=token, more=bool(token), skipped=0, truncated=False)


def search(source, relative, query, limit):
    """Bound explicit filename searches to five list requests per source."""
    params = _listing(source, relative)
    found = []
    with _client(source) as client:
        for _ in range(5):
            page = client.list_objects_v2(**params, MaxKeys=1000)
            for item in _entries(source, page, params["Prefix"]):
                if query in item["name"].casefold():
                    found.append(item)
                    if len(found) >= limit:
                        return found, True
            if not page.get("NextContinuationToken"):
                return found, False
            params["ContinuationToken"] = page["NextContinuationToken"]
    return found, True


def _range(client, target, start, length):
    end = start + length - 1
    result = client.get_object(**target, Range=f"bytes={start}-{end}")
    with closing(result["Body"]) as stream:
        if (result.get("ContentLength") != length or
                not result.get("ContentRange", "").startswith(f"bytes {start}-{end}/")):
            raise ValueError("Endpoint did not honor the byte range")
        return stream.read(length)


def _schema(client, target, suffix, size):
    if suffix in (".csv", ".tsv"):
        prefix = _range(client, target, 0, min(65536, size))
        if size > len(prefix) and b"\n" not in prefix:
            raise ValueError()
        text = prefix.split(b"\n", 1)[0].decode("utf-8-sig")
        names = next(csv.reader([text], delimiter="\t" if suffix == ".tsv" else ",", strict=True))
        return dict(column_count=len(names), columns=[dict(name=k, type="Inferred on read") for k in names[:100]])
    import pyarrow.parquet as pq
    if size < 12:
        raise ValueError()
    trailer = _range(client, target, size - 8, 8)
    length = int.from_bytes(trailer[:4], "little")
    if trailer[4:] != b"PAR1" or not 0 < length <= min(size - 12, 2 * 1024 * 1024):
        raise ValueError()
    footer = _range(client, target, size - 8 - length, length)
    meta = pq.read_metadata(io.BytesIO(b"PAR1" + footer + trailer))
    schema = meta.schema.to_arrow_schema()
    return dict(rows=meta.num_rows, column_count=len(schema),
                columns=[dict(name=f.name, type=str(f.type)) for f in list(schema)[:100]])


def info(source, relative, schema=True):
    if not relative.parts:
        raise StorageError("Choose an object.")
    target = location(source, relative)
    with _client(source) as client:
        meta = client.head_object(**target)
        size = meta["ContentLength"]
        row = dict(source=source["id"], path=str(relative), name=relative.name, folder=False,
                   absolute=source["path"] + "/" + str(relative), size=size,
                   modified=meta["LastModified"].timestamp(), etag=meta["ETag"],
                   version=meta.get("VersionId"), content_type=meta.get("ContentType"))
        suffix = relative.suffix.lower()
        if schema and size and suffix in (".csv", ".tsv", ".parquet"):
            try:
                row.update(_schema(client, dict(target, IfMatch=row["etag"]), suffix, size))
            except (OSError, ValueError, ImportError, NotImplementedError, csv.Error, BotoCoreError, ClientError):
                row["schema_error"] = "Schema unavailable"
        return row


def revision(row):
    return dict(size=row["size"], etag=row["etag"], version=row.get("version"))


def download(source, relative, row, stream):
    with _client(source) as client:
        result = client.get_object(**location(source, relative), IfMatch=row["etag"])
        with closing(result["Body"]) as body:
            if result["ContentLength"] != row["size"]:
                raise StorageError("Object size changed. Refresh and try again.")
            count = 0
            for block in body.iter_chunks(chunk_size=1024 * 1024):
                count += len(block)
                stream.write(block)
            if count != row["size"]:
                raise StorageError("Download incomplete. Try again.")


def upload(source, relative, stream, size):
    if not source["writable"]:
        raise StorageError("This source is read-only.")
    if size > 5 * 1024**3:
        raise StorageError("Catalog uploads support files up to 5 GiB.")
    with _client(source) as client:
        target = location(source, relative)
        # Some compatible services silently ignore conditional PUT. Also check
        # before sending a body to these endpoints. Never retry unconditionally.
        if source["endpoint"]:
            try:
                client.head_object(**target)
            except ClientError as exc:
                if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") != 404:
                    raise
            else:
                raise StorageError("The destination already exists. Choose another name.")
        result = client.put_object(**target, Body=stream, ContentLength=size, IfNoneMatch="*")
        return dict(size=size, etag=result.get("ETag"), version=result.get("VersionId"))

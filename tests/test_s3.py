"""Behavioural tests for S3 access. A fake client stands in for S3 throughout."""

import botocore.exceptions
import pytest

from bepress_importer.archive import ArchiveObject
from bepress_importer.s3 import S3Unavailable, download, list_objects, parse_s3_url


class FakeS3:
    """A bucket held in memory, answering the way an S3 client does."""

    def __init__(self, objects, page_size=2, error=None):
        self.objects = objects  # {(bucket, key): bytes}
        self.page_size = page_size
        self.error = error

    def list_objects_v2(self, Bucket, Prefix="", ContinuationToken=None, **_):
        if self.error:
            raise self.error
        keys = sorted(
            key for bucket, key in self.objects if bucket == Bucket and key.startswith(Prefix)
        )
        start = int(ContinuationToken or 0)
        page = keys[start:start + self.page_size]
        answer = {
            "Contents": [{"Key": key, "Size": len(self.objects[Bucket, key])} for key in page],
            "IsTruncated": start + self.page_size < len(keys),
        }
        if not page:
            del answer["Contents"]
        if answer["IsTruncated"]:
            answer["NextContinuationToken"] = str(start + self.page_size)
        return answer

    def download_file(self, Bucket, Key, Filename, **_):
        if self.error:
            raise self.error
        if (Bucket, Key) not in self.objects:
            raise botocore.exceptions.ClientError(
                {"Error": {"Code": "404", "Message": "Not Found"}}, "HeadObject"
            )
        with open(Filename, "wb") as handle:
            handle.write(self.objects[Bucket, Key])


BUCKET = {
    ("bkt", "archive/site/a/1/Paper.pdf"): b"paper",
    ("bkt", "archive/site/a/1/metadata.xml"): b"<x/>",
    ("bkt", "archive/site/a/2/Thesis.pdf"): b"thesis!",
    ("bkt", "archive/elsewhere/a/1/Other.pdf"): b"other",
    ("another", "archive/site/a/9/Stray.pdf"): b"stray",
}


class TestParseS3Url:
    @pytest.mark.parametrize(
        "url, parts",
        [
            ("s3://b/a/c.pdf", ("b", "a/c.pdf")), ("s3://b/a/", ("b", "a/")),
            ("s3://b", ("b", "")), ("s3://b/", ("b", "")),
            ("s3://b/a b/c%20d.pdf", ("b", "a b/c%20d.pdf")),
        ],
    )
    def test_an_address_is_a_bucket_and_a_key(self, url, parts):
        assert parse_s3_url(url) == parts

    @pytest.mark.parametrize("url", ["https://b/a", "s3://", "b/a", "", "s3:///a"])
    def test_anything_else_is_refused(self, url):
        with pytest.raises(ValueError):
            parse_s3_url(url)


class TestListObjects:
    def test_every_object_under_the_prefix_is_returned_across_pages(self):
        found = list_objects("s3://bkt/archive/site/", client=FakeS3(BUCKET, page_size=2))
        assert found == [
            ArchiveObject("archive/site/a/1/Paper.pdf", 5),
            ArchiveObject("archive/site/a/1/metadata.xml", 4),
            ArchiveObject("archive/site/a/2/Thesis.pdf", 7),
        ]

    def test_a_prefix_with_nothing_under_it_has_no_objects(self):
        assert list_objects("s3://bkt/nothing/here/", client=FakeS3(BUCKET)) == []

    @pytest.mark.parametrize(
        "error",
        [
            botocore.exceptions.NoCredentialsError(),
            botocore.exceptions.ClientError(
                {"Error": {"Code": "AccessDenied", "Message": "Access Denied"}}, "ListObjectsV2"
            ),
            botocore.exceptions.EndpointConnectionError(endpoint_url="https://s3"),
        ],
    )
    def test_s3_refusing_or_out_of_reach_is_reported_as_unavailable(self, error):
        with pytest.raises(S3Unavailable):
            list_objects("s3://bkt/archive/site/", client=FakeS3(BUCKET, error=error))


class TestDownload:
    def test_the_objects_bytes_arrive_at_the_destination(self, tmp_path):
        destination = tmp_path / "cache" / "a" / "Paper.pdf"
        download("s3://bkt/archive/site/a/1/Paper.pdf", destination, client=FakeS3(BUCKET))
        assert destination.read_bytes() == b"paper"

    def test_nothing_else_is_left_beside_it(self, tmp_path):
        destination = tmp_path / "Paper.pdf"
        download("s3://bkt/archive/site/a/1/Paper.pdf", destination, client=FakeS3(BUCKET))
        assert [path.name for path in tmp_path.iterdir()] == ["Paper.pdf"]

    def test_an_existing_file_is_replaced(self, tmp_path):
        destination = tmp_path / "Paper.pdf"
        destination.write_bytes(b"stale and longer")
        download("s3://bkt/archive/site/a/1/Paper.pdf", destination, client=FakeS3(BUCKET))
        assert destination.read_bytes() == b"paper"

    def test_a_missing_object_is_reported_and_leaves_nothing_behind(self, tmp_path):
        destination = tmp_path / "Gone.pdf"
        with pytest.raises(S3Unavailable):
            download("s3://bkt/archive/site/a/1/Gone.pdf", destination, client=FakeS3(BUCKET))
        assert list(tmp_path.iterdir()) == []

    def test_a_failed_download_does_not_damage_a_file_already_there(self, tmp_path):
        destination = tmp_path / "Paper.pdf"
        destination.write_bytes(b"earlier copy")
        error = botocore.exceptions.EndpointConnectionError(endpoint_url="https://s3")
        with pytest.raises(S3Unavailable):
            download("s3://bkt/archive/site/a/1/Paper.pdf", destination,
                     client=FakeS3(BUCKET, error=error))
        assert destination.read_bytes() == b"earlier copy"

    def test_a_transfer_that_gives_up_is_reported_as_unavailable(self, tmp_path):
        import boto3.exceptions

        error = boto3.exceptions.RetriesExceededError(Exception("connection reset"))
        with pytest.raises(S3Unavailable):
            download("s3://bkt/archive/site/a/1/Paper.pdf", tmp_path / "Paper.pdf",
                     client=FakeS3(BUCKET, error=error))
        assert list(tmp_path.iterdir()) == []

    def test_a_destination_that_cannot_be_made_is_reported_as_unavailable(self, tmp_path):
        (tmp_path / "cache").write_text("in the way")  # a file where a directory is needed
        with pytest.raises(S3Unavailable):
            download("s3://bkt/archive/site/a/1/Paper.pdf", tmp_path / "cache" / "Paper.pdf",
                     client=FakeS3(BUCKET))

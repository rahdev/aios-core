"""Tests for aios.utils — hashing, dates, io, text."""

import json
import tempfile
from pathlib import Path

import pytest

from aios.utils.hashing import hash_dict, hash_string, verify_hash
from aios.utils.dates import utc_now, today_str, duration_seconds, parse_iso
from aios.utils.io import write_json, read_json, append_jsonl, read_jsonl
from aios.utils.text import slugify, truncate


class TestHashing:
    def test_deterministic(self):
        d = {"b": 2, "a": 1}
        assert hash_dict(d) == hash_dict(d)

    def test_key_order_irrelevant(self):
        assert hash_dict({"a": 1, "b": 2}) == hash_dict({"b": 2, "a": 1})

    def test_different_data_different_hash(self):
        assert hash_dict({"a": 1}) != hash_dict({"a": 2})

    def test_verify_hash(self):
        d = {"x": 42}
        h = hash_dict(d)
        assert verify_hash(d, h)
        assert not verify_hash({"x": 43}, h)

    def test_hash_string(self):
        assert hash_string("hello") == hash_string("hello")
        assert hash_string("hello") != hash_string("world")


class TestDates:
    def test_utc_now_is_aware(self):
        from datetime import timezone
        dt = utc_now()
        assert dt.tzinfo is not None

    def test_today_str_format(self):
        import re
        assert re.match(r"\d{4}-\d{2}-\d{2}", today_str())

    def test_duration_seconds(self):
        from datetime import datetime, timezone, timedelta
        start = datetime.now(timezone.utc) - timedelta(seconds=2)
        dur = duration_seconds(start)
        assert 1.5 < dur < 5.0

    def test_parse_iso(self):
        dt = parse_iso("2026-06-09T12:00:00+00:00")
        assert dt.year == 2026


class TestIO:
    def test_write_read_json(self, tmp_path):
        data = {"key": "value", "num": 42}
        path = tmp_path / "out.json"
        write_json(path, data)
        assert read_json(path) == data

    def test_append_read_jsonl(self, tmp_path):
        path = tmp_path / "log.jsonl"
        append_jsonl(path, {"a": 1})
        append_jsonl(path, {"a": 2})
        records = read_jsonl(path)
        assert len(records) == 2
        assert records[0]["a"] == 1

    def test_read_jsonl_missing_file(self, tmp_path):
        assert read_jsonl(tmp_path / "missing.jsonl") == []


class TestText:
    def test_slugify(self):
        assert slugify("Hello World!") == "hello-world"
        assert slugify("  spaces  ") == "spaces"

    def test_truncate(self):
        assert truncate("hello world", 8) == "hello..."
        assert truncate("short", 100) == "short"

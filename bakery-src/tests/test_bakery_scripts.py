"""Tests to validate JSON metadata extraction and file generation pipeline"""

import os
import json
from datetime import datetime
from enum import Enum
from glob import glob
from itertools import chain
import unittest.mock
from lxml import etree
from lxml.builder import ElementMaker
import boto3
import botocore.stub
import requests_mock
import requests
import pytest
import re
import http.server
import threading
from urllib.parse import urlparse
from tempfile import TemporaryDirectory
from distutils.dir_util import copy_tree
from PIL import Image, ImageDraw
from pathlib import Path
from filecmp import cmp
import unittest
import sys

try:
    from unittest import mock
except ImportError:
    import mock
import io


from bakery_scripts import (
    jsonify_book,
    disassemble_book,
    link_extras,
    assemble_book_metadata,
    bake_book_metadata,
    check_feed,
    download_exercise_images,
    gdocify_book,
    mathml2png,
    copy_resources_s3,
    fetch_map_resources,
    link_single,
    patch_same_book_links,
    link_rex,
    utils,
    html_parser,
    cnx_models,
    profiler,
    pptify_book,
    excepthook,
    smart_copy,
    print_customizations
)

HERE = os.path.abspath(os.path.dirname(__file__))
TEST_DATA_DIR = os.path.join(HERE, "data")
TEST_JPEG_DIR = os.path.join(HERE, "test_jpeg_colorspace")
SCRIPT_DIR = os.path.join(HERE, "../scripts")
# small JPEG: https://stackoverflow.com/a/2349470/756056
SMALL_JPEG = bytearray(
    [
        0xFF,
        0xD8,  # SOI
        0xFF,
        0xE0,  # APP0
        0x00,
        0x10,
        0x4A,
        0x46,
        0x49,
        0x46,
        0x00,
        0x01,
        0x01,
        0x01,
        0x00,
        0x48,
        0x00,
        0x48,
        0x00,
        0x00,
        0xFF,
        0xDB,  # DQT
        0x00,
        0x43,
        0x00,
        0x03,
        0x02,
        0x02,
        0x02,
        0x02,
        0x02,
        0x03,
        0x02,
        0x02,
        0x02,
        0x03,
        0x03,
        0x03,
        0x03,
        0x04,
        0x06,
        0x04,
        0x04,
        0x04,
        0x04,
        0x04,
        0x08,
        0x06,
        0x06,
        0x05,
        0x06,
        0x09,
        0x08,
        0x0A,
        0x0A,
        0x09,
        0x08,
        0x09,
        0x09,
        0x0A,
        0x0C,
        0x0F,
        0x0C,
        0x0A,
        0x0B,
        0x0E,
        0x0B,
        0x09,
        0x09,
        0x0D,
        0x11,
        0x0D,
        0x0E,
        0x0F,
        0x10,
        0x10,
        0x11,
        0x10,
        0x0A,
        0x0C,
        0x12,
        0x13,
        0x12,
        0x10,
        0x13,
        0x0F,
        0x10,
        0x10,
        0x10,
        0xFF,
        0xC9,  # SOF
        0x00,
        0x0B,
        0x08,
        0x00,
        0x01,
        0x00,
        0x01,
        0x01,
        0x01,
        0x11,
        0x00,
        0xFF,
        0xCC,  # DAC
        0x00,
        0x06,
        0x00,
        0x10,
        0x10,
        0x05,
        0xFF,
        0xDA,  # SOS
        0x00,
        0x08,
        0x01,
        0x01,
        0x00,
        0x00,
        0x3F,
        0x00,
        0xD2,
        0xCF,
        0x20,
        0xFF,
        0xD9,  # EOI
    ]
)
SHA1_SMALL_JPEG = "3f926a37ebed68c971312726a287610cf06135e7"


class MockJpegHTTPRequestHandler(http.server.BaseHTTPRequestHandler):
    """HTTPServer mock request handler"""

    """extremely simple http server for download exercises test"""

    def do_GET(self):  # pylint: disable=invalid-name
        """Handle GET requests"""
        # serve depending on path (not very secure but it's a test anyway)
        path = urlparse(self.path).path
        if path.startswith("/test_jpeg_colorspace/"):
            current_dir = os.path.abspath(os.path.dirname(__file__))
            filename = os.path.join(current_dir, path[1:])
            if os.path.exists(filename):
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.end_headers()
                with open(filename, "rb") as file:
                    self.wfile.write(file.read())
            else:
                self.send_response(404)
        else:  # otherwise just serve the small Jpeg
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.end_headers()
            self.wfile.write(bytes(SMALL_JPEG))

    def log_request(self, code=None, size=None):
        """Don't log anything"""


def test_link_rex_git(tmp_path, mocker):
    xhtml_file = "collection.mathified.xhtml"
    in_dir = tmp_path / "in"
    in_dir.mkdir()

    input_xhtml = os.path.join(TEST_DATA_DIR, xhtml_file)
    input_xhtml_file = in_dir / xhtml_file
    input_xhtml_file.write_bytes(open(input_xhtml, "rb").read())

    doc = etree.parse(str(input_xhtml_file))
    assert len(utils.unformatted_rex_links(doc)) > 0

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    filename = "osbook.rex-linked.xhtml"

    mocker.patch(
        "sys.argv", ["", input_xhtml_file, "idontexistforGit", out_dir, filename]
    )
    link_rex.main()

    outfile = os.path.join(out_dir, filename)
    updated_doc = etree.parse(str(outfile))
    assert len(utils.unformatted_rex_links(updated_doc)) == 0


def test_link_rex_archive(tmp_path, mocker):
    xhtml_file = "collection.mathified.xhtml"
    in_dir = tmp_path / "in"
    in_dir.mkdir()

    book_slugs = os.path.join(TEST_DATA_DIR, "book-slugs.json")
    book_slugs_file = in_dir / "book-slugs.json"
    book_slugs_file.write_bytes(open(book_slugs, "rb").read())

    input_xhtml = os.path.join(TEST_DATA_DIR, xhtml_file)
    input_xhtml_file = in_dir / xhtml_file
    input_xhtml_file.write_bytes(open(input_xhtml, "rb").read())

    doc = etree.parse(str(input_xhtml_file))
    assert len(utils.unformatted_rex_links(doc)) > 0

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    filename = "osbook.rex-linked.xhtml"

    mocker.patch("sys.argv", ["", input_xhtml_file, book_slugs_file, out_dir, filename])
    link_rex.main()

    outfile = os.path.join(out_dir, filename)
    updated_doc = etree.parse(str(outfile))
    assert len(utils.unformatted_rex_links(updated_doc)) == 0


def test_jsonify_book(tmp_path, mocker):
    """Test jsonify_book script"""

    html_content = "<html><body>test body</body></html>"
    toc_content = "<nav>TOC</nav>"
    json_metadata_content = {
        "title": "subsection title",
        "abstract": "subsection abstract",
        "slug": "1-3-subsection-slug",
    }

    mock_uuid = "00000000-0000-0000-0000-000000000000"
    mock_version = "0.0"
    mock_ident_hash = f"{mock_uuid}@{mock_version}"

    disassembled_input_dir = tmp_path / "disassembled"
    disassembled_input_dir.mkdir()

    xhtml_input = disassembled_input_dir / f"{mock_ident_hash}:m00001.xhtml"
    xhtml_input.write_text(html_content)
    toc_input = disassembled_input_dir / "collection.toc.xhtml"
    toc_input.write_text(toc_content)
    json_metadata_input = (
        disassembled_input_dir / f"{mock_ident_hash}:m00001-metadata.json"
    )
    json_metadata_input.write_text(json.dumps(json_metadata_content))

    jsonified_output_dir = tmp_path / "jsonified"
    jsonified_output_dir.mkdir()

    mocker.patch("sys.argv", ["", disassembled_input_dir, tmp_path / "jsonified"])
    jsonify_book.main()

    jsonified_output = jsonified_output_dir / f"{mock_ident_hash}:m00001.json"
    jsonified_output_data = json.loads(jsonified_output.read_text())
    jsonified_toc_output = jsonified_output_dir / "collection.toc.json"
    jsonified_toc_data = json.loads(jsonified_toc_output.read_text())

    assert jsonified_output_data.get("title") == json_metadata_content["title"]
    assert jsonified_output_data.get("abstract") == json_metadata_content["abstract"]
    assert jsonified_output_data.get("slug") == json_metadata_content["slug"]
    assert jsonified_output_data.get("content") == html_content
    assert jsonified_toc_data.get("content") == toc_content


def test_disassemble_book(tmp_path, mocker):
    """Test disassemble_book script"""
    input_baked_xhtml = os.path.join(TEST_DATA_DIR, "collection.baked.xhtml")
    input_baked_metadata = os.path.join(TEST_DATA_DIR, "collection.baked-metadata.json")

    input_dir = tmp_path / "book"
    input_dir.mkdir()

    input_baked_xhtml_file = input_dir / "collection.baked.xhtml"
    input_baked_xhtml_file.write_bytes(open(input_baked_xhtml, "rb").read())
    input_baked_metadata_file = input_dir / "collection.baked-metadata.json"
    input_baked_metadata_file.write_text(open(input_baked_metadata, "r").read())

    disassembled_output = input_dir / "disassembled"
    disassembled_output.mkdir()

    mock_uuid = "-0000-0000-0000-000000000000"
    mock_version = "0.0"
    mock_ident_hash = f"00000000{mock_uuid}@{mock_version}"

    mocker.patch(
        "sys.argv",
        [
            "",
            str(input_baked_xhtml_file),
            str(input_baked_metadata_file),
            "collection",
            str(disassembled_output),
        ],
    )
    disassemble_book.main()

    xhtml_output_files = glob(f"{disassembled_output}/*.xhtml")
    assert len(xhtml_output_files) == 3
    json_output_files = glob(f"{disassembled_output}/*-metadata.json")
    assert len(json_output_files) == 3

    # Check for expected files and metadata that should be generated in
    # this step
    json_output_m42119 = (
        disassembled_output / f"{mock_ident_hash}:00000000{mock_uuid}-metadata.json"
    )
    json_output_m42092 = (
        disassembled_output / f"{mock_ident_hash}:11111111{mock_uuid}-metadata.json"
    )
    m42119_data = json.load(open(json_output_m42119, "r"))
    m42092_data = json.load(open(json_output_m42092, "r"))
    assert (
        m42119_data.get("title") == "Introduction to Science and the Realm of Physics, "
        "Physical Quantities, and Units"
    )
    assert (
        m42119_data.get("slug")
        == "1-introduction-to-science-and-the-realm-of-physics-physical-"
        "quantities-and-units"
    )
    assert m42119_data["abstract"] is None
    assert m42092_data.get("title") == "Physics: An Introduction"
    assert m42092_data.get("slug") == "1-1-physics-an-introduction"
    assert (
        m42092_data.get("abstract")
        == "Explain the difference between a model and a theory"
    )
    assert m42119_data["revised"] == "2018/08/03 15:49:52 -0500"
    assert m42119_data.get("noindex") is True
    assert m42092_data["revised"] is not None
    assert m42092_data.get("noindex") is False
    # Verify the generated timestamp is ISO8601 and includes timezone info
    assert datetime.fromisoformat(m42092_data["revised"]).tzinfo is not None

    toc_output = disassembled_output / "collection.toc.xhtml"
    assert toc_output.exists()
    toc_output_tree = etree.parse(open(toc_output))
    nav = toc_output_tree.xpath(
        "//xhtml:nav", namespaces=html_parser.HTML_DOCUMENT_NAMESPACES
    )
    assert len(nav) == 1
    toc_metadata_output = disassembled_output / "collection.toc-metadata.json"
    assert toc_metadata_output.exists()
    toc_metadata = json.load(open(toc_metadata_output, "r"))
    assert toc_metadata.get("title") == "College Physics"

    # Ensure same-book-links have additional metadata
    m42119_tree = etree.parse(
        open(disassembled_output / f"{mock_ident_hash}:00000000{mock_uuid}.xhtml")
    )
    link = m42119_tree.xpath(
        f"//xhtml:a[@href='/contents/11111111{mock_uuid}#58161']",
        namespaces=html_parser.HTML_DOCUMENT_NAMESPACES,
    )[0]
    link.attrib["data-page-slug"] = "1-1-physics-an-introduction"
    link.attrib["data-page-uuid"] = f"11111111{mock_uuid}"
    assert link.attrib["data-page-fragment"] == "58161"


def test_disassemble_book_empty_baked_metadata(tmp_path, mocker):
    """Test case for disassemble where there may not be associated metadata
    from previous steps in collection.baked-metadata.json
    """
    input_baked_xhtml = os.path.join(TEST_DATA_DIR, "collection.baked.xhtml")

    input_dir = tmp_path / "book"
    input_dir.mkdir()

    input_baked_xhtml_file = input_dir / "collection.baked.xhtml"
    input_baked_xhtml_file.write_bytes(open(input_baked_xhtml, "rb").read())
    input_baked_metadata_file = input_dir / "collection.baked-metadata.json"
    input_baked_metadata_file.write_text(json.dumps({}))

    disassembled_output = input_dir / "disassembled"
    disassembled_output.mkdir()

    mock_uuid = "-0000-0000-0000-000000000000"
    mock_version = "0.0"
    mock_ident_hash = f"00000000{mock_uuid}@{mock_version}"

    mocker.patch(
        "sys.argv",
        [
            "",
            str(input_baked_xhtml_file),
            str(input_baked_metadata_file),
            "collection",
            str(disassembled_output),
        ],
    )
    disassemble_book.main()

    # Check for expected files and metadata that should be generated in this
    # step
    json_output_m42119 = (
        disassembled_output / f"{mock_ident_hash}:00000000{mock_uuid}-metadata.json"
    )
    json_output_m42092 = (
        disassembled_output / f"{mock_ident_hash}:11111111{mock_uuid}-metadata.json"
    )
    m42119_data = json.load(open(json_output_m42119, "r"))
    m42092_data = json.load(open(json_output_m42092, "r"))
    assert m42119_data["abstract"] is None
    assert m42119_data["id"] == f"00000000{mock_uuid}"
    assert m42092_data["abstract"] is None
    assert m42092_data["id"] == f"11111111{mock_uuid}"


def test_canonical_list_order():
    """Test if legacy ordering of canonical books is preserved"""
    canonical_list = os.path.join(SCRIPT_DIR, "canonical-book-list.json")

    with open(canonical_list) as canonical:
        books = json.load(canonical)
        names = [book["_name"] for book in books["canonical_books"]]

    assert {"College Algebra", "Precalculus"}.issubset(set(names))
    assert names.index("College Algebra") < names.index("Precalculus")

    # All 1e books should come after 2e variants
    assert names.index("American Government 2e") < names.index("American Government 1e")
    assert names.index("Biology 2e") < names.index("Biology 1e")
    assert names.index("Chemistry 2e") < names.index("Chemistry 1e")
    assert names.index("Chemistry 2e") < names.index("Chemistry: Atoms First 1e")
    assert names.index("Biology 2e") < names.index("Concepts of Biology")
    assert names.index("Introduction to Sociology 2e") < names.index(
        "Introduction to Sociology 1e"
    )
    assert names.index("Principles of Economics 2e") < names.index(
        "Principles of Economics 1e"
    )
    assert names.index("Principles of Economics 2e") < names.index(
        "Principles of Macroeconomics 1e"
    )
    assert names.index("Principles of Economics 2e") < names.index(
        "Principles of Macroeconomics for AP Courses 1e"
    )
    assert names.index("Principles of Economics 2e") < names.index(
        "Principles of Microeconomics 1e"
    )
    assert names.index("Principles of Economics 2e") < names.index(
        "Principles of Microeconomics for AP Courses 1e"
    )

    # Check for expected ordering within 1e variants
    assert names.index("Biology 1e") < names.index("Concepts of Biology")
    assert names.index("Chemistry 1e") < names.index("Chemistry: Atoms First 1e")
    assert names.index("Principles of Economics 1e") < names.index(
        "Principles of Macroeconomics 1e"
    )
    assert names.index("Principles of Macroeconomics 1e") < names.index(
        "Principles of Microeconomics 1e"
    )
    assert names.index("Principles of Microeconomics 1e") < names.index(
        "Principles of Macroeconomics for AP Courses 1e"
    )
    assert names.index("Principles of Macroeconomics for AP Courses 1e") < names.index(
        "Principles of Microeconomics for AP Courses 1e"
    )


def mock_link_extras(tmp_path, content_dict, contents_dict, extras_dict, page_content):
    input_dir = tmp_path / "linked-extras"
    input_dir.mkdir()

    server = "mock.archive"

    canonical_list = f"{SCRIPT_DIR}/canonical-book-list.json"

    adapter = requests_mock.Adapter()

    content_matcher = re.compile(f"https://{server}/content/")

    def content_callback(request, context):
        module_uuid = content_dict[request.url.split("/")[-1]]
        context.status_code = 301
        context.headers["Location"] = f"https://{server}/contents/{module_uuid}"
        return

    adapter.register_uri("GET", content_matcher, json=content_callback)

    extras_matcher = re.compile(f"https://{server}/extras/")

    def extras_callback(request, context):
        return extras_dict[request.url.split("/")[-1]]

    adapter.register_uri("GET", extras_matcher, json=extras_callback)

    contents_matcher = re.compile(f"https://{server}/contents/")

    def contents_callback(request, context):
        return contents_dict[request.url.split("/")[-1]]

    adapter.register_uri("GET", contents_matcher, json=contents_callback)

    collection_name = "collection.assembled.xhtml"
    collection_input = input_dir / collection_name
    collection_input.write_text(page_content)

    link_extras.transform_links(input_dir, server, canonical_list, adapter)


def test_link_extras_single_match(tmp_path, mocker):
    """Test for link_extras script case with single
    containing book and a canonical match"""

    content_dict = {"m12345": "1234-5678-1234-5678@version"}

    contents_dict = {
        "00000000-0000-0000-0000-000000000000": {
            "tree": {
                "id": "",
                "slug": "",
                "contents": [
                    {"id": "1234-5678-1234-5678@version", "slug": "1234-slug"}
                ],
            }
        }
    }

    extras_dict = {
        "1234-5678-1234-5678@version": {
            "books": [{"ident_hash": "00000000-0000-0000-0000-000000000000@1"}]
        }
    }

    page_content = """
        <html xmlns="http://www.w3.org/1999/xhtml">
        <body>
        <div data-type="page">
        <p><a id="l1"
            href="/contents/internal-uuid"
            class="target-chapter">Intra-book module link</a></p>
        <p><a id="l2"
            href="/contents/m12345"
            class="target-chapter"
            data-book-uuid="otheruuid">Inter-book module link</a></p>
        <p><a id="l3"
            href="#foobar"
            class="autogenerated-content">Reference in page</a></p>
        <p><a id="l4" href="http://www.openstax.org/l/shorturl">
            External shortened link</a></p>
        <p><a id="l5"
            href="/contents/m12345#fragment"
            class="target-chapter"
            data-book-uuid="otheruuid">Inter-book link with fragment</a></p>
        </div>
        </body>
        </html>
    """

    expected_links = [
        [
            ("id", "l1"),
            ("href", "/contents/internal-uuid"),
            ("class", "target-chapter"),
        ],
        [
            ("id", "l2"),
            (
                "href",
                "./00000000-0000-0000-0000-000000000000:1234-5678-1234-5678.xhtml",
            ),
            ("class", "target-chapter"),
            ("data-book-uuid", "00000000-0000-0000-0000-000000000000"),
            ("data-page-slug", "1234-slug"),
        ],
        [
            ("id", "l5"),
            (
                "href",
                "./00000000-0000-0000-0000-000000000000:1234-5678-1234-5678.xhtml#fragment",
            ),
            ("class", "target-chapter"),
            ("data-book-uuid", "00000000-0000-0000-0000-000000000000"),
            ("data-page-slug", "1234-slug"),
        ],
    ]

    mock_link_extras(tmp_path, content_dict, contents_dict, extras_dict, page_content)

    output_dir = tmp_path / "linked-extras"

    collection_output = output_dir / "collection.linked.xhtml"
    tree = etree.parse(str(collection_output))

    parsed_links = tree.xpath(
        '//x:a[@href and starts-with(@href, "/contents/") or starts-with(@href, "./")]',
        namespaces={"x": "http://www.w3.org/1999/xhtml"},
    )

    check_links = [link.items() for link in parsed_links]

    assert check_links == expected_links


def test_link_extras_no_containing(tmp_path, mocker):
    """Test for link_extras script case with no
    containing books"""

    content_dict = {"m12345": "1234-5678-1234-5678@version"}

    contents_dict = {}

    extras_dict = {"1234-5678-1234-5678@version": {"books": []}}

    page_content = """
        <html xmlns="http://www.w3.org/1999/xhtml">
        <body>
        <div data-type="page">
        <p><a id="l1"
            href="/contents/internal-uuid"
            class="target-chapter">Intra-book module link</a></p>
        <p><a id="l2"
            href="/contents/m12345"
            class="target-chapter"
            data-book-uuid="otheruuid">Inter-book module link</a></p>
        <p><a id="l3"
            href="#foobar"
            class="autogenerated-content">Reference in page</a></p>
        <p><a id="l4" href="http://www.openstax.org/l/shorturl">
            External shortened link</a></p>
        </div>
        </body>
        </html>
    """

    with pytest.raises(
        Exception, match=r"(No containing books).*\n(content).*\n(module link)"
    ):
        mock_link_extras(
            tmp_path, content_dict, contents_dict, extras_dict, page_content
        )


def test_link_extras_single_no_match(tmp_path, mocker):
    """Test for link_extras script case with single
    containing book and no canonical match"""

    content_dict = {"m12345": "1234-5678-1234-5678@version"}

    contents_dict = {
        "4664c267-cd62-4a99-8b28-1cb9b3aee347": {
            "tree": {
                "id": "",
                "slug": "",
                "contents": [
                    {"id": "1234-5678-1234-5678@version", "slug": "1234-slug"}
                ],
            }
        }
    }

    extras_dict = {
        "1234-5678-1234-5678@version": {
            "books": [{"ident_hash": "4664c267-cd62-4a99-8b28-1cb9b3aee347@1"}]
        }
    }

    page_content = """
        <html xmlns="http://www.w3.org/1999/xhtml">
        <body>
        <div data-type="page">
        <p><a id="l1"
            href="/contents/internal-uuid"
            class="target-chapter">Intra-book module link</a></p>
        <p><a id="l2"
            href="/contents/m12345"
            class="target-chapter"
            data-book-uuid="otheruuid">Inter-book module link</a></p>
        <p><a id="l3"
            href="#foobar"
            class="autogenerated-content">Reference in page</a></p>
        <p><a id="l4" href="http://www.openstax.org/l/shorturl">
            External shortened link</a></p>
        </div>
        </body>
        </html>
    """

    expected_links = [
        [
            ("id", "l1"),
            ("href", "/contents/internal-uuid"),
            ("class", "target-chapter"),
        ],
        [
            ("id", "l2"),
            (
                "href",
                "./4664c267-cd62-4a99-8b28-1cb9b3aee347:1234-5678-1234-5678.xhtml",
            ),
            ("class", "target-chapter"),
            ("data-book-uuid", "4664c267-cd62-4a99-8b28-1cb9b3aee347"),
            ("data-page-slug", "1234-slug"),
        ],
    ]

    mock_link_extras(tmp_path, content_dict, contents_dict, extras_dict, page_content)

    output_dir = tmp_path / "linked-extras"

    collection_output = output_dir / "collection.linked.xhtml"
    tree = etree.parse(str(collection_output))

    parsed_links = tree.xpath(
        '//x:a[@href and starts-with(@href, "/contents/") or starts-with(@href, "./")]',
        namespaces={"x": "http://www.w3.org/1999/xhtml"},
    )

    check_links = [link.items() for link in parsed_links]

    assert check_links == expected_links


def test_link_extras_multi_match(tmp_path, mocker):
    """Test for link_extras script case with multiple
    containing book and a canonical match"""

    content_dict = {"m12345": "1234-5678-1234-5678@version"}

    contents_dict = {
        "4664c267-cd62-4a99-8b28-1cb9b3aee347": {
            "tree": {
                "id": "",
                "slug": "",
                "contents": [
                    {"id": "1234-5678-1234-5678@version", "slug": "1234-slug"}
                ],
            }
        }
    }

    extras_dict = {
        "1234-5678-1234-5678@version": {
            "books": [
                {"ident_hash": "00000000-0000-0000-0000-000000000000@1"},
                {"ident_hash": "4664c267-cd62-4a99-8b28-1cb9b3aee347@1"},
            ]
        }
    }

    page_content = """
        <html xmlns="http://www.w3.org/1999/xhtml">
        <body>
        <div data-type="page">
        <p><a id="l1"
            href="/contents/internal-uuid"
            class="target-chapter">Intra-book module link</a></p>
        <p><a id="l2"
            href="/contents/m12345"
            class="target-chapter"
            data-book-uuid="otheruuid">Inter-book module link</a></p>
        <p><a id="l3"
            href="#foobar"
            class="autogenerated-content">Reference in page</a></p>
        <p><a id="l4" href="http://www.openstax.org/l/shorturl">
            External shortened link</a></p>
        </div>
        </body>
        </html>
    """

    expected_links = [
        [
            ("id", "l1"),
            ("href", "/contents/internal-uuid"),
            ("class", "target-chapter"),
        ],
        [
            ("id", "l2"),
            (
                "href",
                "./4664c267-cd62-4a99-8b28-1cb9b3aee347:1234-5678-1234-5678.xhtml",
            ),
            ("class", "target-chapter"),
            ("data-book-uuid", "4664c267-cd62-4a99-8b28-1cb9b3aee347"),
            ("data-page-slug", "1234-slug"),
        ],
    ]

    mock_link_extras(tmp_path, content_dict, contents_dict, extras_dict, page_content)

    output_dir = tmp_path / "linked-extras"

    collection_output = output_dir / "collection.linked.xhtml"
    tree = etree.parse(str(collection_output))

    parsed_links = tree.xpath(
        '//x:a[@href and starts-with(@href, "/contents/") or starts-with(@href, "./")]',
        namespaces={"x": "http://www.w3.org/1999/xhtml"},
    )

    check_links = [link.items() for link in parsed_links]

    assert check_links == expected_links


def test_link_extras_multi_no_match(tmp_path, mocker):
    """Test for link_extras script case with multiple
    containing book and a canonical match"""

    content_dict = {"m12345": "1234-5678-1234-5678@version"}

    contents_dict = {}

    extras_dict = {
        "1234-5678-1234-5678@version": {
            "books": [
                {"ident_hash": "00000000-0000-0000-0000-000000000000@1"},
                {"ident_hash": "11111111-1111-1111-1111-111111111111@1"},
            ]
        }
    }

    page_content = """
        <html xmlns="http://www.w3.org/1999/xhtml">
        <body>
        <div data-type="page">
        <p><a id="l1"
            href="/contents/internal-uuid"
            class="target-chapter">Intra-book module link</a></p>
        <p><a id="l2"
            href="/contents/m12345"
            class="target-chapter"
            data-book-uuid="otheruuid">Inter-book module link</a></p>
        <p><a id="l3"
            href="#foobar"
            class="autogenerated-content">Reference in page</a></p>
        <p><a id="l4" href="http://www.openstax.org/l/shorturl">
            External shortened link</a></p>
        </div>
        </body>
        </html>
    """

    with pytest.raises(
        Exception, match=r"(no canonical).*\n.*(content).*\n.*(link).*\n.*(containing)"
    ):
        mock_link_extras(
            tmp_path, content_dict, contents_dict, extras_dict, page_content
        )


def test_link_extras_page_slug_not_found(tmp_path):
    """Test for exception if page slug is not found"""
    content_dict = {"m12345": "1234-5678-1234-5678@version"}

    contents_dict = {
        "00000000-0000-0000-0000-000000000000": {
            "tree": {"id": "", "slug": "", "contents": [{"id": "", "slug": ""}]}
        }
    }

    extras_dict = {
        "1234-5678-1234-5678@version": {
            "books": [{"ident_hash": "00000000-0000-0000-0000-000000000000@1"}]
        }
    }

    page_content = """
        <html xmlns="http://www.w3.org/1999/xhtml">
        <body>
        <div data-type="page">
        <p><a id="l1"
            href="/contents/m12345"
            class="target-chapter"
            data-book-uuid="otheruuid">Inter-book module link</a></p>
        </div>
        </body>
        </html>
    """

    with pytest.raises(Exception, match=r"(Could not find page slug for module)"):
        mock_link_extras(
            tmp_path, content_dict, contents_dict, extras_dict, page_content
        )


def test_link_extras_page_slug_resolver(requests_mock):
    """Test page slug resolver in link_extras script"""
    requests_mock.get(
        "/contents/4664c267-cd62-4a99-8b28-1cb9b3aee347",
        json={
            "tree": {
                "id": "",
                "slug": "",
                "contents": [
                    {"id": "1234-5678-1234-5678@version", "slug": "1234-slug"},
                    {"id": "1111-2222-3333-4444@version", "slug": "1111-slug"},
                ],
            }
        },
    )

    page_slug_resolver = link_extras.gen_page_slug_resolver(
        requests.Session(), "mock.archive"
    )

    res = page_slug_resolver(
        "4664c267-cd62-4a99-8b28-1cb9b3aee347", "1234-5678-1234-5678@version"
    )
    assert res == "1234-slug"
    assert requests_mock.call_count == 1
    # Query slug for different page in same book to ensure the mocker isn't
    # called again
    requests_mock.reset_mock()
    res = page_slug_resolver(
        "4664c267-cd62-4a99-8b28-1cb9b3aee347", "1111-2222-3333-4444@version"
    )
    assert res == "1111-slug"
    assert requests_mock.call_count == 0

    # Test for unmatched slug
    res = page_slug_resolver("4664c267-cd62-4a99-8b28-1cb9b3aee347", "foobar@version")
    assert res is None


def test_assemble_book_metadata(tmp_path, mocker):
    """Test assemble_book_metadata script"""
    input_assembled_book = os.path.join(
        TEST_DATA_DIR, "assembled-book", "collection.assembled.xhtml"
    )

    input_uuid_to_revised = tmp_path / "uuid-to-revised-map.json"
    with open(input_uuid_to_revised, "w") as f:
        json.dump(
            {
                "m42119": "2018/08/03 15:49:52 -0500",
                "m42092": "2018/09/18 09:55:13.413 GMT-5",
            },
            f,
        )

    assembled_metadata_output = tmp_path / "collection.assembed-metadata.json"

    mocker.patch(
        "sys.argv",
        ["", input_assembled_book, input_uuid_to_revised, assembled_metadata_output],
    )
    assemble_book_metadata.main()

    assembled_metadata = json.loads(assembled_metadata_output.read_text())
    assert (
        assembled_metadata["00000000-0000-0000-0000-000000000000@1.6"]["abstract"]
        is None
    )
    assert (
        "Explain the difference between a model and a theory"
        in assembled_metadata["11111111-0000-0000-0000-000000000000@1.10"]["abstract"]
    )
    assert (
        assembled_metadata["11111111-0000-0000-0000-000000000000@1.10"]["revised"]
        == "2018-09-18T09:55:13.413000-05:00"
    )
    assert (
        assembled_metadata["00000000-0000-0000-0000-000000000000@1.6"]["revised"]
        == "2018-08-03T15:49:52-05:00"
    )


def test_assemble_book_metadata_empty_revised_json(tmp_path, mocker):
    """Test assemble_book_metadata script when the revised JSON is empty
    to confirm it will fallback to metadata in assembled file
    """
    input_assembled_book = os.path.join(
        TEST_DATA_DIR, "assembled-book", "collection.assembled.xhtml"
    )

    input_uuid_to_revised = tmp_path / "uuid-to-revised-map.json"
    input_uuid_to_revised.write_text(json.dumps({}))

    assembled_metadata_output = tmp_path / "collection.assembed-metadata.json"

    mocker.patch(
        "sys.argv",
        ["", input_assembled_book, input_uuid_to_revised, assembled_metadata_output],
    )
    assemble_book_metadata.main()

    assembled_metadata = json.loads(assembled_metadata_output.read_text())
    assert (
        assembled_metadata["11111111-0000-0000-0000-000000000000@1.10"]["revised"]
        == "2018-09-18T09:55:13.413000-05:00"
    )
    assert (
        assembled_metadata["00000000-0000-0000-0000-000000000000@1.6"]["revised"]
        == "2018-08-03T15:49:52-05:00"
    )


def test_bake_book_metadata(tmp_path, mocker):
    """Test bake_book_metadata script"""
    input_raw_metadata = os.path.join(
        TEST_DATA_DIR, "collection.assembled-metadata.json"
    )
    input_baked_xhtml = os.path.join(TEST_DATA_DIR, "collection.baked.xhtml")
    output_baked_book_metadata = tmp_path / "collection.toc-metadata.json"
    book_uuid = "031da8d3-b525-429c-80cf-6c8ed997733a"
    book_slugs = [{"uuid": book_uuid, "slug": "test-book-slug"}]
    book_slugs_input = tmp_path / "book-slugs.json"
    book_slugs_input.write_text(json.dumps(book_slugs))

    with open(input_baked_xhtml, "r") as baked_xhtml:
        binder = html_parser.reconstitute(baked_xhtml)
        book_ident_hash = binder.ident_hash

    mocker.patch(
        "sys.argv",
        [
            "",
            input_raw_metadata,
            input_baked_xhtml,
            book_uuid,
            book_slugs_input,
            output_baked_book_metadata,
        ],
    )
    bake_book_metadata.main()

    baked_metadata = json.loads(output_baked_book_metadata.read_text())
    book_metadata = baked_metadata[book_ident_hash]

    assert isinstance(book_metadata["tree"], dict) is True
    assert "contents" in book_metadata["tree"].keys()
    assert "license" in book_metadata.keys()
    assert book_metadata["revised"] == "2021-02-26T10:51:35.574000-06:00"
    assert "College Physics" in book_metadata["title"]
    assert book_metadata["slug"] == "test-book-slug"
    assert book_metadata["id"] == "injected_id"
    assert book_metadata["version"] == "injected_version"
    assert book_metadata["legacy_id"] == "injected_legacy_id"
    assert book_metadata["legacy_version"] == "injected_legacy_version"
    assert book_metadata["language"] == "en"


def test_bake_book_metadata_git(tmp_path, mocker):
    """Test bake_book_metadata script with git storage inputs"""
    input_baked_xhtml = os.path.join(TEST_DATA_DIR, "collection.baked-single.xhtml")
    input_raw_metadata = tmp_path / "collection.assembled-metadata.json"
    output_baked_book_metadata = tmp_path / "collection.toc-metadata.json"

    input_raw_metadata.write_text(json.dumps({}))

    with open(input_baked_xhtml, "r") as baked_xhtml:
        binder = html_parser.reconstitute(baked_xhtml)
        book_ident_hash = binder.ident_hash

    mocker.patch(
        "sys.argv",
        [
            "",
            input_raw_metadata,
            input_baked_xhtml,
            "",
            "",
            output_baked_book_metadata,
        ],
    )
    bake_book_metadata.main()

    baked_metadata = json.loads(output_baked_book_metadata.read_text())
    book_metadata = baked_metadata[book_ident_hash]

    assert isinstance(book_metadata["tree"], dict) is True
    assert "contents" in book_metadata["tree"].keys()
    assert "license" in book_metadata.keys()
    assert book_metadata["revised"] == "2019-08-30T16:35:37.569966-05:00"
    assert "College Physics" in book_metadata["title"]
    assert book_metadata["slug"] == "physics"
    assert book_metadata["id"] == "c7795d04-cfca-4ec6-a30f-f48d06336635"
    assert book_metadata["version"] == "1.2.3"
    assert book_metadata["language"] == "en"


def test_check_feed(mocker):
    """Test check_feed script"""

    input_book_feed = [
        {
            "repository_name": "osbooks-introduction-sociology",
            "code_version": "20210224.204120",
            "uuid": "02040312-72c8-441e-a685-20e9333f3e1d",
            "slug": "introduction-sociology-2e",
            "committed_at": "2022-02-09T17:32:00+00:00",
            "consumer": "REX",
            "commit_sha": "247752b30f009818f9ae90b0e6fe1a0b0fdbac4e",
        },
        # It should queue this version
        {
            "repository_name": "osbooks-introduction-sociology",
            "code_version": "20210224.204120",
            "uuid": "02040312-72c8-441e-a685-20e9333f3e1e",
            "slug": "introduction-sociology-not-2e",
            "committed_at": "2022-02-09T17:32:00+00:00",
            "consumer": "REX",
            "commit_sha": "ffffffffffffffffffffffffffffffffffffffff",
        },
        # It should NOT try to queue this version: repo and commit match prev
        {
            "repository_name": "osbooks-introduction-sociology",
            "code_version": "20210224.204120",
            "uuid": "02040312-72c8-441e-a685-20e9333f3e1d",
            "slug": "introduction-sociology-not-2e",
            "committed_at": "2022-02-09T17:32:00+00:00",
            "consumer": "REX",
            "commit_sha": "247752b30f009818f9ae90b0e6fe1a0b0fdbac4e",
        },
    ]

    api_root = "https://mock.corgi"

    class MockJsonResponse:
        def __init__(self, json_value):
            self.json_value = json_value

        def json(self):
            return self.json_value

        def raise_for_status(self):
            pass


    class MockApi:
        def __init__(self, book_feed, version_json):
            self.book_feed = book_feed
            self.version_json = version_json

        def get(self, url):
            if "/api/abl" in url:
                return self.book_feed
            elif "/api/pipeline-version" in url:
                return self.version_json


    # We'll use the botocore stubber to play out a simple scenario to test the
    # script where we'll trigger multiple invocations to "build" all books
    # above. Documenting this in words just to help with readability and
    # maintainability.
    #
    # Expected s3 requests / responses by invocation:
    #
    #
    # Invocation 1:
    #   - Book
    #       - Initial check for .complete: head_object => Return a 404
    #       - Check for .pending head_object => Return a 404
    #       - put_object by script with book data
    #       - put_object by script with .pending state
    #
    # Invocation 2 (git):
    #   - Book
    #       - Check for .complete => head_object return object

    queue_state_bucket = "queue-state-bucket"
    queue_filename = "queue-state-filename.json"
    code_version = "20210101.00000001"
    state_prefix = "foobar"

    s3_client = boto3.client("s3")
    s3_stubber = botocore.stub.Stubber(s3_client)

    # Let's not risk creating spam by accident
    assert os.getenv("SLACK_WEBHOOKS", "") == ""
    assert os.getenv("SLACK_POST_PARAMS", "") == ""

    def _stubber_add_head_object_404(expected_key):
        s3_stubber.add_client_error(
            "head_object",
            service_error_meta={"Code": "404"},
            expected_params={
                "Bucket": queue_state_bucket,
                "Key": expected_key,
            },
        )

    def _stubber_add_head_object(expected_key):
        s3_stubber.add_response(
            "head_object",
            {},
            expected_params={
                "Bucket": queue_state_bucket,
                "Key": expected_key,
            },
        )

    def _stubber_add_put_object(expected_key, expected_body):
        s3_stubber.add_response(
            "put_object",
            {},
            expected_params={
                "Bucket": queue_state_bucket,
                "Key": expected_key,
                "Body": expected_body,
            },
        )
    
    def _stubber_delete_object(expected_key):
        s3_stubber.add_response(
            "delete_object",
            {},
            expected_params={
                "Bucket": queue_state_bucket,
                "Key": expected_key,
            },
        )

    # Add expected calls for git books

    book = {
        "repo": input_book_feed[0]["repository_name"],
        "version": input_book_feed[0]["commit_sha"],
        "metadata": {"is_latest": True}
    }

    repo1 = input_book_feed[0]["repository_name"]
    vers1 = input_book_feed[0]["commit_sha"]
    repo2 = input_book_feed[1]["repository_name"]
    vers2 = input_book_feed[1]["commit_sha"]
    # entry skipped because it is included in the first
    # repo3 = input_book_feed[2]["repository_name"]
    # vers3 = input_book_feed[2]["commit_sha"]

    # Book: Check for .complete file
    _stubber_add_head_object_404(
        f"{code_version}/.{state_prefix}.{repo1}@{vers1}.complete"
    )

    # Book: Check for .pending file
    _stubber_add_head_object_404(
        f"{code_version}/.{state_prefix}.{repo1}@{vers1}.pending"
    )

    # Book: Put book data
    _stubber_add_put_object(queue_filename, json.dumps(book))

    # Book: Put book .pending
    _stubber_add_put_object(
        f"{code_version}/.{state_prefix}.{repo1}@{vers1}.pending",
        botocore.stub.ANY,
    )

    _stubber_add_head_object_404(f"{code_version}/notification.complete")

    # Book repo 1: Check for .complete file
    _stubber_add_head_object(
        f"{code_version}/.{state_prefix}.{repo1}@{vers1}.complete"
    )

    # Book repo 2: This one is complete, no action
    _stubber_add_head_object(
        f"{code_version}/.{state_prefix}.{repo2}@{vers2}.complete"
    )

    _stubber_add_head_object_404(f"{code_version}/notification.complete")
    _stubber_add_put_object(
        f"{code_version}/notification.complete",
        botocore.stub.ANY
    )

    s3_stubber.activate()

    mocker.patch("boto3.client", lambda service: s3_client)

    mocker.patch(
        "sys.argv",
        [
            "",
            api_root,
            code_version,
            queue_state_bucket,
            queue_filename,
            1,
            state_prefix,
        ],
    )

    send_slack_message = check_feed.send_slack_message
    mock_send_slack_message = unittest.mock.Mock(wraps=send_slack_message)
    mock_datetime = unittest.mock.Mock()
    mock_datetime.now.return_value = datetime.fromtimestamp(0)
    mock_version_json = MockJsonResponse([
        {"position": 0, "version": code_version},
    ])

    mock_book_feed = MockJsonResponse(input_book_feed)
    api = MockApi(mock_book_feed, mock_version_json)

    check_feed.requests.get = api.get

    with (
        unittest.mock.patch(
            'bakery_scripts.check_feed.send_slack_message', mock_send_slack_message
        ),
        unittest.mock.patch(
            'bakery_scripts.check_feed.datetime', mock_datetime
        )
    ):
        for _ in range(2):
            check_feed.main()
    
    # Should try to send one slack notification
    assert [call.args for call in mock_send_slack_message.call_args_list] == [
        (
            'WebHosting Pipeline Status Update\n'
            '\n'
            'Version: 20210101.00000001\n'
            'Build Status: Complete ✅\n'
            'Completion Time: 1970-01-01T00:00:00+00:00\n'
            'Books Built: 2\n'
            'Total Books: 2\n'
            'Failed Builds: 0',
        ),
    ]

    s3_stubber.assert_no_pending_responses()

    _stubber_add_head_object(f"{code_version}/notification.complete")    

    mocker.patch(
        "sys.argv",
        [
            "",
            api_root,
            code_version,
            queue_state_bucket,
            queue_filename,
            0,
            state_prefix,
        ],
    )
    with unittest.mock.patch(
        'bakery_scripts.check_feed.send_slack_message', mock_send_slack_message
    ):
        check_feed.main()
    
    # Should not try to send another slack notification
    assert mock_send_slack_message.call_count == 1

    s3_stubber.assert_no_pending_responses()

    second_book_feed = [
        {
            "repository_name": "osbooks-introduction-sociology",
            "code_version": "20210224.204120",
            "uuid": "02040312-72c8-441e-a685-20e9333f3e1e",
            "slug": "introduction-sociology-not-2e",
            "committed_at": "2022-02-09T17:32:00+00:00",
            "consumer": "REX",
            "commit_sha": "1" * 40,
        },
    ]

    repo1 = second_book_feed[0]["repository_name"]
    vers1 = second_book_feed[0]["commit_sha"]
    book = {"repo": repo1, "version": vers1, "metadata": {"is_latest": False}}

    mock_book_feed = MockJsonResponse(second_book_feed)
    mock_version_json = MockJsonResponse([
        # Newer pipeline version means this is not the latest version of this build
        {"position": 0, "version": "20210101.00000002"},
    ])
    api = MockApi(mock_book_feed, mock_version_json)
    check_feed.requests.get = api.get

    # Book: Check for .complete file
    _stubber_add_head_object_404(
        f"{code_version}/.{state_prefix}.{repo1}@{vers1}.complete"
    )

    # Book: Check for .pending file
    _stubber_add_head_object_404(
        f"{code_version}/.{state_prefix}.{repo1}@{vers1}.pending"
    )

    # Book: Put book data
    _stubber_add_put_object(queue_filename, json.dumps(book))

    # Book: Put book .pending
    _stubber_add_put_object(
        f"{code_version}/.{state_prefix}.{repo1}@{vers1}.pending",
        botocore.stub.ANY,
    )

    # We did notify
    _stubber_add_head_object(f"{code_version}/notification.complete")
    # We want to reset
    _stubber_delete_object(f"{code_version}/notification.complete")

    # Book repo 1: Check for .complete file
    _stubber_add_head_object(
        f"{code_version}/.{state_prefix}.{repo1}@{vers1}.complete"
    )

    # Now we notify about completion again
    _stubber_add_head_object_404(f"{code_version}/notification.complete")
    _stubber_add_put_object(
        f"{code_version}/notification.complete",
        botocore.stub.ANY
    )

    mocker.patch(
        "sys.argv",
        [
            "",
            api_root,
            code_version,
            queue_state_bucket,
            queue_filename,
            1,
            state_prefix,
        ],
    )

    with (
        unittest.mock.patch(
            'bakery_scripts.check_feed.send_slack_message', mock_send_slack_message
        ),
        unittest.mock.patch(
            'bakery_scripts.check_feed.datetime', mock_datetime
        )
    ):
        for _ in range(2):
            check_feed.main()
    
    # Note that the numbers shown for books built are incongruous because
    # the number is based on the book feed input
    # In the first test, the feed has 2 books to build
    # In the second test, the feed has 1 book to build
    # So the number is actually the count of books on the ABL that are complete
    assert [call.args for call in mock_send_slack_message.call_args_list] == [
        (
            'WebHosting Pipeline Status Update\n'
            '\n'
            'Version: 20210101.00000001\n'
            'Build Status: Complete ✅\n'
            'Completion Time: 1970-01-01T00:00:00+00:00\n'
            'Books Built: 2\n'
            'Total Books: 2\n'
            'Failed Builds: 0',
        ),
        (
            'WebHosting Pipeline Status Update\n'
            '\n'
            'Version: 20210101.00000001\n'
            'Build Status: Running ▶️\n'
            'Start Time: 1970-01-01T00:00:00+00:00\n'
            'Books Queued: 1',
        ),
        (
            'WebHosting Pipeline Status Update\n'
            '\n'
            'Version: 20210101.00000001\n'
            'Build Status: Complete ✅\n'
            'Completion Time: 1970-01-01T00:00:00+00:00\n'
            'Books Built: 1\n'
            'Total Books: 1\n'
            'Failed Builds: 0',
        ),
    ]
    
    s3_stubber.assert_no_pending_responses()


@pytest.fixture
def capsys(capsys):
    # Override capsys fixture to include stderr
    class CustomCapture(object):
        def __init__(self, capsys):
            self.capsys = capsys

        def write(self, message):
            self.capsys.write(message)

        def flush(self):
            pass

    class CustomStderr(object):
        def __init__(self, capsys):
            self.capsys = capsys

        def write(self, message):
            self.capsys.stderr.write(message)

        def flush(self):
            pass

    sys.stdout = CustomCapture(capsys)
    sys.stderr = CustomStderr(capsys)
    yield capsys
    sys.stdout = sys.__stdout__
    sys.stderr = sys.__stderr__


@pytest.mark.parametrize("webhook_urls,post_params,status", [
    (("single_webhook",), [], 200),
    (("webhook1", "webhook2"), [], 200),
    (
        [],
        [
            {
                "token": "1234",
                "as_user": "slack_user",
                "link_names": True,
                "channel": "slack_channel",
            }
        ],
        200
    ),
    (("single_webhook",), [], 403),
    ([], [{}], 400),
])
def test_check_feed_slack_messages(capsys, webhook_urls, post_params, status):
    with (
        unittest.mock.patch.dict(os.environ, clear=True) as env,
        unittest.mock.patch('bakery_scripts.check_feed.requests') as mock_requests,
    ):
        expected_message = "Test Message"
        response = unittest.mock.Mock()
        response.status_code = status
        if status != 200:
            def create_error():
                raise Exception(str(status))
            response.raise_for_status = create_error

        mock_requests.post.return_value = response
        if webhook_urls:
            env.update({"SLACK_WEBHOOKS": ",".join(webhook_urls)})
        if post_params:
            env.update({"SLACK_POST_PARAMS": json.dumps(post_params)})
        
        check_feed.send_slack_message(expected_message)
        assert mock_requests.post.call_count == len(webhook_urls) + len(post_params)

        assert [
            {"args": call.args, "kwargs": call.kwargs}
            for call in mock_requests.post.call_args_list
        ] == [
            {"args": (webhook,), "kwargs": {"json": {"text": expected_message}}}
            for webhook in webhook_urls
        ] + [
            {
                "args": ("https://slack.com/api/chat.postMessage",),
                "kwargs": {"data": {**params, "text": expected_message}}
            }
            for params in post_params
        ]
        if status != 200:
            captured = capsys.readouterr()
            assert captured.err.strip() == f"Error sending message: {status}"


def test_check_feed_slack_messages_invalid_input(capsys):
    with (
        unittest.mock.patch.dict(os.environ, clear=True) as env,
        unittest.mock.patch('bakery_scripts.check_feed.requests') as mock_requests,
    ):
        env.update({"SLACK_POST_PARAMS": "invalid_json"})
        check_feed.send_slack_message("doesn't matter")
        captured = capsys.readouterr()
        assert captured.err.startswith("Invalid JSON in SLACK_POST_PARAMS")
        assert mock_requests.post.call_count == 0
        env.update({"SLACK_POST_PARAMS": json.dumps("not a dict")})
        check_feed.send_slack_message("doesn't matter")
        captured = capsys.readouterr()
        assert captured.err.startswith("Invalid post params")
        assert mock_requests.post.call_count == 0


def test_patch_same_book_links(tmp_path, mocker):
    """Test patch_same_book_links script"""
    input_dir = tmp_path / "disassembled"
    input_dir.mkdir()
    output_dir = tmp_path / "internal-linked"
    output_dir.mkdir()

    book_metadata = {"id": "bookuuid1", "version": "version"}

    page_content = """
        <html xmlns="http://www.w3.org/1999/xhtml">
        <body>
        <div data-type="page">
        <p><a id="l1"
            href="/contents/internal-uuid"
            data-page-uuid="internal-uuid"
            data-page-slug="l1-page-slug"
            data-page-fragment=""
            class="target-chapter">Intra-book module link</a></p>
        <p><a id="l2"
            href="./otheruuid:external-uuid"
            class="target-chapter"
            data-book-uuid="otheruuid"
            data-page-slug="l2-page-slug">Inter-book module link</a></p>
        <p><a id="l3"
            href="#foobar"
            class="autogenerated-content">Reference in page</a></p>
        <p><a id="l4" href="http://www.openstax.org/l/shorturl">
            External shortened link</a></p>
        <p><a id="l5"
            href="/contents/internal-uuid#foobar"
            data-page-uuid="internal-uuid"
            data-page-slug="l1-page-slug"
            data-page-fragment="foobar"
            class="target-chapter">Intra-book module link with fragment</a></p>
        </div>
        </body>
        </html>
    """

    toc_input = input_dir / "collection.toc.xhtml"
    toc_input.write_text("DUMMY")
    book_metadata_input = input_dir / "collection.toc-metadata.json"
    book_metadata_input.write_text(json.dumps(book_metadata))
    page_name = "bookuuid1@version:pageuuid1.xhtml"
    page_input = input_dir / page_name
    page_input.write_text(page_content)

    mocker.patch("sys.argv", ["", input_dir, output_dir, "collection"])
    patch_same_book_links.main()

    page_output = output_dir / page_name
    assert page_output.exists()

    expected_links_by_id = {
        "l1": "./bookuuid1@version:internal-uuid.xhtml",
        "l2": "./otheruuid:external-uuid",
        "l3": "#foobar",
        "l4": "http://www.openstax.org/l/shorturl",
        "l5": "./bookuuid1@version:internal-uuid.xhtml#foobar",
    }

    updated_doc = etree.parse(str(page_output))

    for node in updated_doc.xpath(
        "//x:a[@href]",
        namespaces={"x": "http://www.w3.org/1999/xhtml"},
    ):
        assert expected_links_by_id[node.attrib["id"]] == node.attrib["href"]


@pytest.mark.asyncio
async def test_gdocify_book(tmp_path, mocker):
    """Test gdocify_book script"""

    input_dir = tmp_path / "disassembled"
    input_dir.mkdir()
    output_dir = tmp_path / "gdocified"
    output_dir.mkdir()

    page_content = """
        <html xmlns="http://www.w3.org/1999/xhtml">
        <body>
        <div data-type="page">
        <p><a id="l1"
            href="/contents/internal-uuid"
            data-page-uuid="internal-uuid"
            data-page-slug="l1-page-slug"
            data-page-fragment=""
            class="target-chapter">Intra-book module link</a></p>
        <p><a id="l2"
            href="./otheruuid:external-uuid"
            class="target-chapter"
            data-book-uuid="otheruuid"
            data-page-slug="l2-page-slug">Inter-book module link</a></p>
        <p><a id="l3"
            href="#foobar"
            class="autogenerated-content">Reference in page</a></p>
        <p><a id="l4" href="http://www.openstax.org/l/shorturl">
            External shortened link</a></p>
        <p><a id="l5"
            href="/contents/internal-uuid#foobar"
            data-page-uuid="internal-uuid"
            data-page-slug="l1-page-slug"
            data-page-fragment="foobar"
            class="target-chapter">Intra-book module link with fragment</a></p>
        <p><iframe src="http://www.example.com/"></iframe></p>
        <math>
            <mrow>
                <mtext mathvariant="bold-italic">x</mtext>
            </mrow>
        </math>
        <math>
            <semantics>
                <mrow>
                    <mrow>
                        <mrow>
                            <msubsup>
                                <mrow>
                                    <mi>N</mi>
                                    <mo>′</mo>
                                </mrow>
                                <mrow>
                                    <mtext>R</mtext>
                                </mrow>
                            </msubsup>
                        </mrow>
                        <mrow></mrow>
                    </mrow>
                </mrow>
                <annotation-xml encoding="MathML-Content">
                    <semantics>
                        <mrow>
                            <mrow>
                                <msubsup>
                                    <mrow>
                                        <mi>N</mi>
                                        <mo>′</mo>
                                    </mrow>
                                    <mrow>
                                        <mtext>R</mtext>
                                    </mrow>
                                </msubsup>
                            </mrow>
                            <mrow></mrow>
                        </mrow>
                        <annotation encoding="StarMath 5.0"> size 12{ { {N}} sup { x } rSub { size 8{R} } } {}</annotation>
                    </semantics>
                </annotation-xml>
            </semantics>
        </math>
        <math>
            <semantics>
                <mi>N</mi>
                <annotation encoding="StarMath 5.0">{N}</annotation>
            </semantics>
        </math>
        <math>
            <semantics>
                <mrow>
                    <mo>–</mo>
                    <mi>N</mi>
                </mrow>
                <mrow>
                    <mo>–∞</mo>
                </mrow>
                <mrow>
                    <mo>–identifier</mo>
                </mrow>
                <mrow>
                    <mo>-20</mo>
                </mrow>
                <mrow>
                    <mo>cos</mo>
                </mrow>
                <mrow>
                    <mo>20</mo>
                </mrow>
                <mrow>
                    <mo>&#x201c;UNICODE QUOTES&#x201d;</mo>
                </mrow>
                <mrow>
                    <mo>Not an operator</mo>
                </mrow>
                <mrow>
                    <mo> </mo>
                </mrow>
                <mrow>
                    <mo>&#x00a0;</mo>
                </mrow>
                <mrow>
                    <mn>4̸</mn>
                </mrow>
            </semantics>
        </math>
        </div>
        </body>
        </html>
    """  # noqa: E501

    l1_page_metadata = {"slug": "l1-page-slug"}

    book_slugs = [
        {"uuid": "bookuuid1", "slug": "bookuuid1-slug"},
        {"uuid": "otheruuid", "slug": "otheruuid-slug"},
    ]

    # Populate a dummy TOC to confirm it is ignored
    toc_input = input_dir / "collection.toc.xhtml"
    toc_input.write_text("DUMMY")
    page_name = "bookuuid1@version:pageuuid1.xhtml"
    page_input = input_dir / page_name
    page_input.write_text(page_content)
    l1_page_metadata_name = "bookuuid1@version:internal-uuid-metadata.json"
    l1_page_metadata_input = input_dir / l1_page_metadata_name
    book_slugs_input = tmp_path / "book-slugs.json"
    book_slugs_input.write_text(json.dumps(book_slugs))
    worker_count = 1

    l1_page_metadata_input.write_text(json.dumps(l1_page_metadata))

    # Test complete script
    mocker.patch(
        "sys.argv", ["", input_dir, output_dir, book_slugs_input, worker_count]
    )
    await gdocify_book.run_async()

    page_output = output_dir / page_name
    assert page_output.exists()

    expected_links_by_id = {
        "l1": "http://openstax.org/books/bookuuid1-slug/pages/l1-page-slug",
        "l2": "http://openstax.org/books/otheruuid-slug/pages/l2-page-slug",
        "l3": "#foobar",
        "l4": "http://www.openstax.org/l/shorturl",
        "l5": "http://openstax.org/books/bookuuid1-slug/" "pages/l1-page-slug#foobar",
    }

    updated_doc = etree.parse(str(page_output))

    for node in updated_doc.xpath(
        "//x:a[@href]",
        namespaces={"x": "http://www.w3.org/1999/xhtml"},
    ):
        assert expected_links_by_id[node.attrib["id"]] == node.attrib["href"]

    for node in updated_doc.xpath(
        '//x:*[@mathvariant="bold-italic"]',
        namespaces={"x": "http://www.w3.org/1999/xhtml"},
    ):
        assert "mi" == node.tag.split("}")[1]

    # Was mo converted to mi in this case?
    assert (
        "mi"
        == updated_doc.xpath(
            '//*[text() = "–identifier"]',
            namespaces={"x": "http://www.w3.org/1999/xhtml"},
        )[0].tag.split("}")[1]
    )

    # Was mo converted to mn in this case?
    assert (
        "mn"
        == updated_doc.xpath(
            '//*[text() = "-20"]',
            namespaces={"x": "http://www.w3.org/1999/xhtml"},
        )[0].tag.split("}")[1]
    )

    # Was mo converted to mtext in this case?
    assert (
        "mtext"
        == updated_doc.xpath(
            '//*[text() = "“UNICODE QUOTES”"]',  # Not an error
            namespaces={"x": "http://www.w3.org/1999/xhtml"},
        )[0].tag.split("}")[1]
    )

    # Were mo's containing whitespace converted to mtext?
    assert (
        "mtext"
        == updated_doc.xpath(
            '//*[text() = " "]',
            namespaces={"x": "http://www.w3.org/1999/xhtml"},
        )[0].tag.split("}")[1]
    )

    assert (
        "mtext"
        == updated_doc.xpath(
            '//*[text() = "\xa0"]',
            namespaces={"x": "http://www.w3.org/1999/xhtml"},
        )[0].tag.split("}")[1]
    )

    # Do all mo tags contain only whitelisted characters?
    for node in updated_doc.xpath(
        "//x:mo",
        namespaces={"x": "http://www.w3.org/1999/xhtml"},
    ):
        if node.text is not None:
            text_len = len(node.text)
            assert text_len > 0
            if text_len == 1:
                assert node.text in utils.CHARLISTS["mo_single"]
            else:
                assert node.text in utils.CHARLISTS["mo_multi"]

    # Are all mi tags free of blacklisted characters?
    for node in updated_doc.xpath(
        "//x:mi",
        namespaces={"x": "http://www.w3.org/1999/xhtml"},
    ):
        if node.text is not None:
            assert not any(
                char in node.text for char in utils.CHARLISTS["mi_blacklist"]
            )

    unwanted_nodes = updated_doc.xpath(
        "//x:annotation-xml",
        namespaces={"x": "http://www.w3.org/1999/xhtml"},
    )
    assert len(unwanted_nodes) == 0

    unwanted_nodes = updated_doc.xpath(
        "//x:annotation",
        namespaces={"x": "http://www.w3.org/1999/xhtml"},
    )
    assert len(unwanted_nodes) == 0

    unwanted_nodes = updated_doc.xpath(
        "//x:msubsup[count(*) < 3]",
        namespaces={"x": "http://www.w3.org/1999/xhtml"},
    )
    assert len(unwanted_nodes) == 0

    unwanted_nodes = updated_doc.xpath(
        "//x:msub[count(*) > 2]",
        namespaces={"x": "http://www.w3.org/1999/xhtml"},
    )
    assert len(unwanted_nodes) == 0

    msub_nodes = updated_doc.xpath(
        "//x:msub",
        namespaces={"x": "http://www.w3.org/1999/xhtml"},
    )
    assert len(msub_nodes) == 1

    unwanted_nodes = updated_doc.xpath(
        "//x:iframe",
        namespaces={"x": "http://www.w3.org/1999/xhtml"},
    )
    assert len(unwanted_nodes) == 0

    unwanted_nodes = updated_doc.xpath(
        '//x:mi[contains(text(), "\u0338")]|//x:mn[contains(text(), "\u0338")]',
        namespaces={"x": "http://www.w3.org/1999/xhtml"},
    )
    assert len(unwanted_nodes) == 0

    # Test fix_jpeg_colorspace

    # use a simplified RESOURCES_FOLDER path for testing
    mocker.patch("bakery_scripts.gdocify_book.RESOURCES_FOLDER", "./")
    mocker.patch(
        "bakery_scripts.gdocify_book.USWEBCOATEDSWOP_ICC",
        "/usr/share/color/icc/ghostscript/default_cmyk.icc",
    )

    def resolve_img_path(img_filename, out_dir):
        return (out_dir / img_filename).resolve().absolute()

    with TemporaryDirectory() as temp_dir:
        # copy test JPEGs into a temporal dir
        copy_tree(TEST_JPEG_DIR, temp_dir)

        rf = "./"
        rgb = rf + "rgb.jpg"
        rgb_broken = rf + "rgb_broken.jpg"
        cmyk = rf + "cmyk.jpg"
        cmyk_no_profile = rf + "cmyk_no_profile.jpg"
        cmyk_broken = rf + "cmyk_broken.jpg"
        greyscale = rf + "greyscale.jpg"
        greyscale_broken = rf + "greyscale_broken.jpg"
        png = rf + "original_public_domain.png"

        old_dir = os.getcwd()
        os.chdir(temp_dir)

        # convert to RGB
        await gdocify_book.fix_jpeg_colorspace(resolve_img_path(cmyk, Path(temp_dir)))

        im = Image.open(os.path.join(temp_dir, cmyk))
        assert im.mode == "RGB"
        im.close()

        copy_tree(TEST_JPEG_DIR, temp_dir)  # reset test case
        im = Image.open(os.path.join(temp_dir, cmyk))
        assert im.mode == "CMYK"
        im.close()
        im = Image.open(os.path.join(temp_dir, cmyk_no_profile))
        assert im.mode == "CMYK"
        im.close()

        # convert no profile fully to RGB
        await gdocify_book.fix_jpeg_colorspace(
            resolve_img_path(cmyk_no_profile, Path(temp_dir))
        )

        im = Image.open(os.path.join(temp_dir, cmyk))
        assert im.mode == "CMYK"
        im.close()
        im = Image.open(os.path.join(temp_dir, cmyk_no_profile))
        assert im.mode == "RGB"
        im.close()

        copy_tree(TEST_JPEG_DIR, temp_dir)  # reset test case
        im = Image.open(os.path.join(temp_dir, cmyk))
        assert im.mode == "CMYK"
        im.close()
        im = Image.open(os.path.join(temp_dir, cmyk_no_profile))
        assert im.mode == "CMYK"
        im.close()

        # keep sure only CMYK is converted
        xhtml = """
            <html xmlns="http://www.w3.org/1999/xhtml">
            <body>
                <img src="{0}" />
                <img src="{0}" />
                <img src="{1}" />
                <a href="{3}">hallo</a>
                <img src="{2}" />
                <img src="{1}" />
                <a href="{1}">hallo2</a>
                <a href="{4}">hallo3</a>
            </body>
            </html>
        """.format(
            rgb, greyscale, png, cmyk, cmyk_no_profile
        )
        doc = etree.fromstring(xhtml)
        async with gdocify_book.AsyncJobQueue(worker_count) as queue:
            for img_filename in gdocify_book.get_img_resources(doc, Path(temp_dir)):
                queue.put_nowait(gdocify_book.fix_jpeg_colorspace(img_filename))

        assert cmp(os.path.join(TEST_JPEG_DIR, rgb), os.path.join(temp_dir, rgb))
        assert cmp(
            os.path.join(TEST_JPEG_DIR, greyscale), os.path.join(temp_dir, greyscale)
        )
        assert cmp(os.path.join(TEST_JPEG_DIR, png), os.path.join(temp_dir, png))

        im = Image.open(os.path.join(temp_dir, cmyk))
        assert im.mode == "RGB"
        im.close()

        im = Image.open(os.path.join(temp_dir, cmyk_no_profile))
        assert im.mode == "RGB"
        im.close()

        # convert non existing
        # this is a corner case which should not happen in the pipeline
        with pytest.raises(Exception, match=r"^Error\: Resource file not existing\:.*"):
            await gdocify_book.fix_jpeg_colorspace(
                resolve_img_path("./idontexist.jpg", Path(temp_dir))
            )

        copy_tree(TEST_JPEG_DIR, temp_dir)  # reset test case
        im = Image.open(os.path.join(temp_dir, cmyk))
        assert im.mode == "CMYK"
        im.close()
        im = Image.open(os.path.join(temp_dir, cmyk_no_profile))
        assert im.mode == "CMYK"
        im.close()

        # don't fix invalid images
        xhtml = """
            <html xmlns="http://www.w3.org/1999/xhtml">
            <body>
                <img src="{0}" />
                <a href="{0}" />
                <img src="{1}" />
                <img src="{2}" />
                <img src="{4}" />
                <img src="{3}" />
                <img src="{4}" />
            </body>
            </html>
        """.format(
            rgb_broken, greyscale_broken, cmyk, cmyk_broken, png
        )
        doc = etree.fromstring(xhtml)
        # should only give warnings but should not break
        async with gdocify_book.AsyncJobQueue(worker_count) as queue:
            for img_filename in gdocify_book.get_img_resources(doc, Path(temp_dir)):
                queue.put_nowait(gdocify_book.fix_jpeg_colorspace(img_filename))

        im = Image.open(os.path.join(temp_dir, cmyk))
        assert im.mode == "RGB"
        im.close()

        assert cmp(
            os.path.join(TEST_JPEG_DIR, cmyk_broken),
            os.path.join(temp_dir, cmyk_broken),
        )
        assert cmp(
            os.path.join(TEST_JPEG_DIR, rgb_broken), os.path.join(temp_dir, rgb_broken)
        )
        assert cmp(
            os.path.join(TEST_JPEG_DIR, greyscale_broken),
            os.path.join(temp_dir, greyscale_broken),
        )
        assert cmp(os.path.join(TEST_JPEG_DIR, png), os.path.join(temp_dir, png))

        copy_tree(TEST_JPEG_DIR, temp_dir)  # reset test case
        im = Image.open(os.path.join(temp_dir, cmyk))
        assert im.mode == "CMYK"
        im.close()

        mocker.patch(
            "bakery_scripts.gdocify_book._convert_cmyk2rgb_embedded_profile",
            return_value="mogrify -invalid",
        )
        with pytest.raises(Exception, match=r"^Error converting file.*"):
            await gdocify_book.fix_jpeg_colorspace(
                resolve_img_path(cmyk, Path(temp_dir))
            )

        os.chdir(old_dir)


def test_linkify_figures():
    """Test linkify_figures moves figure ids to nested spans"""
    doc_content = """
        <html xmlns="http://www.w3.org/1999/xhtml">
        <body>
        <figure id="fig1"><p>Figure with id</p></figure>
        <figure id="fig2"><img src="test.png"/></figure>
        <figure><p>Figure without id</p></figure>
        </body>
        </html>
    """
    doc = etree.fromstring(doc_content.encode())
    ns = {"x": "http://www.w3.org/1999/xhtml"}

    gdocify_book.linkify_figures(doc)

    # Check figure with id="fig1" now has a span child with that id
    fig1 = doc.xpath('//x:figure[x:span[@id="fig1"]]', namespaces=ns)
    assert len(fig1) == 1
    assert fig1[0].get("id") is None
    assert fig1[0][0].tag == "{http://www.w3.org/1999/xhtml}span"
    assert fig1[0][0].get("id") == "fig1"

    # Check figure with id="fig2"
    fig2 = doc.xpath('//x:figure[x:span[@id="fig2"]]', namespaces=ns)
    assert len(fig2) == 1
    assert fig2[0].get("id") is None

    # Check figure without id is unchanged (no span added)
    figs_without_span = doc.xpath('//x:figure[not(x:span)]', namespaces=ns)
    assert len(figs_without_span) == 1
    assert figs_without_span[0].get("id") is None


def test_fix_headings():
    """Test fix_headings upgrades heading levels when no h1 exists"""
    ns = {"x": "http://www.w3.org/1999/xhtml"}

    # Test case 1: No h1, should upgrade h2->h1, h3->h2, etc.
    doc_content = """
        <html xmlns="http://www.w3.org/1999/xhtml">
        <body>
        <h2>Title</h2>
        <h3>Subtitle</h3>
        <h4>Section</h4>
        </body>
        </html>
    """
    doc = etree.fromstring(doc_content)
    gdocify_book.fix_headings(doc)

    assert len(doc.xpath('//x:h1', namespaces=ns)) == 1
    assert len(doc.xpath('//x:h2', namespaces=ns)) == 1
    assert len(doc.xpath('//x:h3', namespaces=ns)) == 1
    assert len(doc.xpath('//x:h4', namespaces=ns)) == 0

    # Test case 2: h1 already exists, should not change anything
    doc_content = """
        <html xmlns="http://www.w3.org/1999/xhtml">
        <body>
        <h1>Title</h1>
        <h2>Subtitle</h2>
        <h3>Section</h3>
        </body>
        </html>
    """
    doc = etree.fromstring(doc_content)
    gdocify_book.fix_headings(doc)

    assert len(doc.xpath('//x:h1', namespaces=ns)) == 1
    assert len(doc.xpath('//x:h2', namespaces=ns)) == 1
    assert len(doc.xpath('//x:h3', namespaces=ns)) == 1

    # Test case 3: Only h3 and h4, should upgrade by 2 levels
    doc_content = """
        <html xmlns="http://www.w3.org/1999/xhtml">
        <body>
        <h3>Title</h3>
        <h4>Subtitle</h4>
        </body>
        </html>
    """
    doc = etree.fromstring(doc_content)
    gdocify_book.fix_headings(doc)

    assert len(doc.xpath('//x:h1', namespaces=ns)) == 1
    assert len(doc.xpath('//x:h2', namespaces=ns)) == 1
    assert len(doc.xpath('//x:h3', namespaces=ns)) == 0
    assert len(doc.xpath('//x:h4', namespaces=ns)) == 0

    # Test case 4: No headings at all, should not fail
    doc_content = """
        <html xmlns="http://www.w3.org/1999/xhtml">
        <body>
        <p>No headings here</p>
        </body>
        </html>
    """
    doc = etree.fromstring(doc_content)
    gdocify_book.fix_headings(doc)  # Should not raise


def test_mathml2png(tmp_path, mocker):
    """Test python parts of mathml2png"""

    # ==================================
    # test mathjax svg invalid xml patch
    # ==================================

    invalid_svg_parts = """<svg><g data-semantic-operator="<"/></svg>"""
    supposed_patched_svg_parts = """<svg><g data-semantic-operator="&lt;"/></svg>"""
    patched_svg_parts = mathml2png.patch_mathjax_svg_invalid_xml(invalid_svg_parts)
    assert patched_svg_parts == supposed_patched_svg_parts

    # real world svg parts
    invalid_svg_parts = """<svg>
    <g data-semantic-operator="relseq,<" data-mml-node="mo" data-semantic-type="relation" data-semantic-role="inequality" data-semantic-id="9" data-semantic-parent="19" transform="translate(3260.3, 0)" />
    </svg>"""  # noqa: E501
    supposed_patched_svg_parts = """<svg>
    <g data-semantic-operator="relseq,&lt;" data-mml-node="mo" data-semantic-type="relation" data-semantic-role="inequality" data-semantic-id="9" data-semantic-parent="19" transform="translate(3260.3, 0)" />
    </svg>"""  # noqa: E501
    patched_svg_parts = mathml2png.patch_mathjax_svg_invalid_xml(invalid_svg_parts)
    assert patched_svg_parts == supposed_patched_svg_parts

    # does not happen in real world but test the regEx patching anyway with multiple lines
    invalid_svg_parts = """<svg>
    <g data-semantic-operator="<right" />
    <g data-semantic-operator="left<" />
    <g data-semantic-operator="in<between" />
    <g data-semantic-operator="donothingleft>" />
    <g data-semantic-operator=">donothingright" />
    <g data-semantic-operator="donothing>inbetween" />
    </svg>"""
    supposed_patched_svg_parts = """<svg>
    <g data-semantic-operator="&lt;right" />
    <g data-semantic-operator="left&lt;" />
    <g data-semantic-operator="in&lt;between" />
    <g data-semantic-operator="donothingleft>" />
    <g data-semantic-operator=">donothingright" />
    <g data-semantic-operator="donothing>inbetween" />
    </svg>"""
    patched_svg_parts = mathml2png.patch_mathjax_svg_invalid_xml(invalid_svg_parts)
    assert patched_svg_parts == supposed_patched_svg_parts

    # Multiple operators should not happen to my knowledge. (therealmarv)
    # Test the breaking failure of the edge case within the edge case.
    invalid_svg_parts = """<svg>
    <g data-semantic-operator="<<" />
    </svg>"""
    with pytest.raises(Exception, match=r"^Failed to generate valid XML out of SVG.*"):
        mathml2png.patch_mathjax_svg_invalid_xml(invalid_svg_parts)

    # Invalid unpatchable XML should also break the execution
    invalid_svg_parts = "<svg><HelloImNotValid></svg>"
    with pytest.raises(Exception, match=r"^Failed to generate valid XML out of SVG.*"):
        mathml2png.patch_mathjax_svg_invalid_xml(invalid_svg_parts)


# The ANY_VALUE and ANY_PARAM classes contain some shenanigans to allow us to use
# 2 different sets of expected params passed to the botocore stubber in any order
# Checking ANY_VALUE for equality constrains the valid param indexes in ANY_PARAM
class ANY_VALUE:
    def __init__(self, any_param, values):
        self.any_param = any_param
        self.values = values

    def __eq__(self, other):
        new_valid_param_indexes = []
        for value_index, param_index in enumerate(self.any_param.valid_param_indexes):
            if other == self.values[value_index]:
                new_valid_param_indexes.append(param_index)
        self.any_param.valid_param_indexes = new_valid_param_indexes
        return new_valid_param_indexes != []

    def __repr__(self):
        return f"<ANY OF {self.values}>"


class ANY_PARAM:
    # We want enums but don't want all the Enum class methods
    ABSENT = Enum("ANY_PARAM", "ABSENT").ABSENT

    def __init__(self, params):
        self.params = params
        self.valid_param_indexes = range(0, len(self.params))

    def __repr__(self):
        return f"<ANY OF {self.params}>"

    def __getitem__(self, key):
        values = []
        for param_index in self.valid_param_indexes:
            param = self.params[param_index]
            if key in param:
                values.append(param[key])
            else:
                values.append(self.ABSENT)
        return ANY_VALUE(self, values)

    def keys(self):
        result = []
        for param_index in self.valid_param_indexes:
            param = self.params[param_index]
            for key in param:
                if key not in result:
                    result.append(key)
        return result

    def items(self):
        for key in self.keys():
            any_value = self[key]
            if all(value == self.ABSENT for value in any_value.values):
                continue
            yield key, any_value


def test_copy_resource_s3(tmp_path, mocker):
    """Test copy_resource_s3 script"""

    resource_sha = "fffe62254ef635871589a848b65db441318171eb"
    resource_a_name = resource_sha
    resource_b_name = resource_sha + ".json"

    book_dir = tmp_path / "col11762"
    book_dir.mkdir()
    resources_dir = book_dir / "resources"
    resources_dir.mkdir()

    resource_a = resources_dir / resource_a_name
    resource_b = resources_dir / resource_b_name

    # copy over the test data a to the tmp_path
    resource_a_data = os.path.join(TEST_DATA_DIR, resource_a_name)
    resource_a_data = open(resource_a_data, "rb").read()
    resource_a.write_bytes(resource_a_data)

    # copy over the test data b to the tmp_path
    resource_b_data = os.path.join(TEST_DATA_DIR, resource_b_name)
    resource_b_data = open(resource_b_data, "rb").read()
    resource_b.write_bytes(resource_b_data)

    bucket = "distribution-bucket-1234"
    prefix = "master/resources"

    key_a = prefix + "/" + resource_a_name
    key_b = prefix + "/" + resource_sha + "-unused.json"

    s3_client = boto3.client("s3")
    s3_stubber = botocore.stub.Stubber(s3_client)
    s3_stubber.add_response(
        "list_objects",
        {},
        expected_params={"Bucket": bucket, "Prefix": prefix + "/", "Delimiter": "/"},
    )
    for _ in [0, 1]:
        s3_stubber.add_response(
            "put_object",
            {},
            expected_params=ANY_PARAM(
                [
                    {
                        "Body": botocore.stub.ANY,
                        "Bucket": bucket,
                        "ContentType": "application/json",
                        "Key": key_b,
                    },
                    {
                        "Body": botocore.stub.ANY,
                        "Bucket": bucket,
                        "ContentType": "image/jpeg",
                        "Key": key_a,
                        "Metadata": {"height": "192", "width": "241"},
                    },
                ]
            ),
        )
    s3_stubber.activate()

    mocked_session = boto3.session.Session
    mocked_session.client = mocker.MagicMock(return_value=s3_client)
    mocker.patch("boto3.session.Session", mocked_session)
    mocker.patch("sys.argv", ["", resources_dir, bucket, prefix])

    os.environ["AWS_ACCESS_KEY_ID"] = "dummy-key"
    os.environ["AWS_SECRET_ACCESS_KEY"] = "dummy-secret"

    copy_resources_s3.main()

    del os.environ["AWS_ACCESS_KEY_ID"]
    del os.environ["AWS_SECRET_ACCESS_KEY"]

    s3_stubber.assert_no_pending_responses()
    s3_stubber.deactivate()


def test_copy_resource_s3_environment(tmp_path, mocker):
    """Test copy_resource_s3 script errors without aws credentials"""

    book_dir = tmp_path / "col11762"
    book_dir.mkdir()
    resources_dir = book_dir / "resources"
    resources_dir.mkdir()

    dist_bucket = "distribution-bucket-1234"
    dist_bucket_prefix = "master/resources"

    s3_client = boto3.client("s3")
    s3_stubber = botocore.stub.Stubber(s3_client)
    s3_stubber.add_response(
        "list_objects",
        {},
        expected_params={
            "Bucket": dist_bucket,
            "Prefix": dist_bucket_prefix + "/",
            "Delimiter": "/",
        },
    )
    s3_stubber.activate()

    mocked_session = boto3.session.Session
    mocked_session.client = mocker.MagicMock(return_value=s3_client)

    mocker.patch("boto3.session.Session", mocked_session)

    mocker.patch("sys.argv", ["", resources_dir, dist_bucket, dist_bucket_prefix])

    with pytest.raises(OSError):
        copy_resources_s3.main()

    s3_stubber.assert_no_pending_responses()
    s3_stubber.deactivate()


def test_s3_existence(tmp_path, mocker):
    """Test copy_resource_s3.test_s3_existence function"""

    resource_name = "fffe62254ef635871589a848b65db441318171eb.json"
    bucket = "distribution-bucket-1234"
    key = "master/resources/" + resource_name
    resource = os.path.join(TEST_DATA_DIR, resource_name)
    test_resource = {
        "input_metadata_file": resource,
        "output_s3": key,
    }

    aws_key = "dummy-key"
    aws_secret = "dummy-secret"
    aws_token = None

    s3_client = boto3.client("s3")
    s3_stubber = botocore.stub.Stubber(s3_client)
    s3_stubber.add_response(
        "head_object",
        {"ETag": "14e273e6f416c4b90a071f59ac01206a"},
        expected_params={
            "Bucket": bucket,
            "Key": key,
        },
    )
    s3_stubber.activate()

    upload_resource = copy_resources_s3.check_s3_existence(
        aws_key, aws_secret, aws_token, bucket, [test_resource], disable_check=False
    )[0]

    test_input_metadata = test_resource["input_metadata_file"]
    test_output_s3 = test_resource["output_s3"]
    uploaded_input_metadata = upload_resource["input_metadata_file"]
    uploaded_output_s3 = upload_resource["output_s3"]

    assert test_input_metadata == uploaded_input_metadata
    assert test_output_s3 == uploaded_output_s3

    s3_stubber.deactivate()


def test_s3_existence_404(tmp_path, mocker):
    """Test copy_resource_s3.test_s3_existence
    function errors with wrong file name"""

    resource_name = "fffe62254ef635871589a848b65db441318171eb"
    bucket = "distribution-bucket-1234"
    key = "master/resources/" + resource_name

    wrong_resource = "babybeluga.json"
    test_resource = os.path.join(TEST_DATA_DIR, wrong_resource)
    resource_for_test = {
        "input_metadata_file": test_resource,
        "output_s3": key,
    }

    aws_key = "dummy-key"
    aws_secret = "dummy-secret"
    aws_token = None

    s3_client = boto3.client("s3")
    s3_stubber = botocore.stub.Stubber(s3_client)
    s3_stubber.activate()

    with pytest.raises(FileNotFoundError):
        copy_resources_s3.check_s3_existence(
            aws_key,
            aws_secret,
            aws_token,
            bucket,
            [resource_for_test],
            disable_check=False,
        )

    s3_stubber.assert_no_pending_responses()
    s3_stubber.deactivate()


def test_s3_existence_async_error(tmp_path, mocker):
    """Test copy_resource_s3.test_s3_existence
    function errors with wrong file name"""

    book_dir = tmp_path / "col11762"
    book_dir.mkdir()
    resources_dir = book_dir / "resources"
    resources_dir.mkdir()

    # Create a fake resource with a name that looks like sha1_filepattern
    (resources_dir / ("a" * 40)).touch()

    dist_bucket = "distribution-bucket-1234"
    dist_bucket_prefix = "master/resources"

    s3_client = boto3.client("s3")
    s3_stubber = botocore.stub.Stubber(s3_client)
    s3_stubber.add_response(
        "list_objects",
        {},
        expected_params={
            "Bucket": dist_bucket,
            "Prefix": dist_bucket_prefix + "/",
            "Delimiter": "/",
        },
    )
    s3_stubber.activate()

    mocked_session = boto3.session.Session
    mocked_session.client = mocker.MagicMock(return_value=s3_client)

    mocker.patch("boto3.session.Session", mocked_session)

    mocker.patch("sys.argv", ["", resources_dir, dist_bucket, dist_bucket_prefix])

    os.environ["AWS_ACCESS_KEY_ID"] = "dummy-key"
    os.environ["AWS_SECRET_ACCESS_KEY"] = "dummy-secret"

    # check_s3_existence raises FileNotFoundError because our made up resource
    # has no metadata json accompanying it
    with pytest.raises(FileNotFoundError):
        copy_resources_s3.main()

    del os.environ["AWS_ACCESS_KEY_ID"]
    del os.environ["AWS_SECRET_ACCESS_KEY"]

    s3_stubber.assert_no_pending_responses()
    s3_stubber.deactivate()


def test_s3_upload_async_error(tmp_path, mocker):
    """Test copy_resource_s3.test_s3_existence
    function errors with wrong file name"""

    book_dir = tmp_path / "col11762"
    book_dir.mkdir()
    resources_dir = book_dir / "resources"
    resources_dir.mkdir()

    # Create a fake resource with a name that looks like sha1_filepattern
    (resources_dir / ("a" * 40)).touch()
    (resources_dir / ("a" * 40)).with_suffix(".json").touch()

    dist_bucket = "distribution-bucket-1234"
    dist_bucket_prefix = "master/resources"

    s3_client = boto3.client("s3")
    s3_stubber = botocore.stub.Stubber(s3_client)
    s3_stubber.add_response(
        "list_objects",
        {},
        expected_params={
            "Bucket": dist_bucket,
            "Prefix": dist_bucket_prefix + "/",
            "Delimiter": "/",
        },
    )
    s3_stubber.activate()

    mocked_session = boto3.session.Session
    mocked_session.client = mocker.MagicMock(return_value=s3_client)

    mocker.patch("boto3.session.Session", mocked_session)

    mocker.patch("sys.argv", ["", resources_dir, dist_bucket, dist_bucket_prefix])

    os.environ["AWS_ACCESS_KEY_ID"] = "dummy-key"
    os.environ["AWS_SECRET_ACCESS_KEY"] = "dummy-secret"

    class MySuperSpecificTestException(Exception):
        pass

    def raise_exception(*args, **kwargs):
        raise MySuperSpecificTestException()

    def mock_exists(*args, **kwargs):
        from collections import defaultdict

        return [defaultdict(str)] * len(kwargs["resources"])

    copy_resources_s3.check_s3_existence = mock_exists
    copy_resources_s3.upload_s3 = raise_exception

    with pytest.raises(MySuperSpecificTestException):
        copy_resources_s3.main()

    del os.environ["AWS_ACCESS_KEY_ID"]
    del os.environ["AWS_SECRET_ACCESS_KEY"]

    s3_stubber.assert_no_pending_responses()
    s3_stubber.deactivate()


def test_async_feeder_error(tmp_path, mocker):
    """Test copy_resource_s3.test_s3_existence
    function errors with wrong file name"""

    book_dir = tmp_path / "col11762"
    book_dir.mkdir()
    resources_dir = book_dir / "resources"
    resources_dir.mkdir()

    # Create a fake resource with a name that looks like sha1_filepattern
    (resources_dir / ("a" * 40)).touch()
    (resources_dir / ("a" * 40)).with_suffix(".json").touch()

    dist_bucket = "distribution-bucket-1234"
    dist_bucket_prefix = "master/resources"

    s3_client = boto3.client("s3")
    s3_stubber = botocore.stub.Stubber(s3_client)
    s3_stubber.add_response(
        "list_objects",
        {},
        expected_params={
            "Bucket": dist_bucket,
            "Prefix": dist_bucket_prefix + "/",
            "Delimiter": "/",
        },
    )
    s3_stubber.activate()

    mocked_session = boto3.session.Session
    mocked_session.client = mocker.MagicMock(return_value=s3_client)

    mocker.patch("boto3.session.Session", mocked_session)

    mocker.patch("sys.argv", ["", resources_dir, dist_bucket, dist_bucket_prefix])

    os.environ["AWS_ACCESS_KEY_ID"] = "dummy-key"
    os.environ["AWS_SECRET_ACCESS_KEY"] = "dummy-secret"

    def mock_exists(*args, **kwargs):
        # Return an empty dict to cause a key error
        return [{}]

    copy_resources_s3.check_s3_existence = mock_exists

    # The feeder should surface the key error that will happen in the
    # upload_arg_gen
    with pytest.raises(KeyError) as e:
        copy_resources_s3.main()
    assert "input_metadata_file" in str(e)

    del os.environ["AWS_ACCESS_KEY_ID"]
    del os.environ["AWS_SECRET_ACCESS_KEY"]

    s3_stubber.assert_no_pending_responses()
    s3_stubber.deactivate()


def test_fetch_map_resources_no_env_variable(tmp_path, mocker):
    """Test fetch-map-resources script without environment variable set"""
    book_dir = tmp_path / "book_slug/fetched-book-group/raw/modules"
    original_resources_dir = tmp_path / "book_slug/fetched-book-group/raw/media"
    original_interactive_dir = (
        tmp_path / "book_slug/fetched-book-group/raw/media/interactive"
    )
    resources_parent_dir = tmp_path / "book_slug"
    initial_resources_dir = resources_parent_dir / "x-initial-resources"
    dom_resources_dir = "resources"
    unused_resources_dir = tmp_path / "unused-resources"
    commit_sha = "0000000"

    book_dir.mkdir(parents=True)
    original_resources_dir.mkdir(parents=True)
    original_interactive_dir.mkdir(parents=True)

    interactive = original_interactive_dir / "index.xhtml"
    interactive_content = (
        "<!DOCTYPE html>"
        '<html xmlns="http://www.w3.org/1999/xhtml" lang="en-US">'
        "<body>"
        "<p>Hello! I am an interactive. I should eventually have CSS and javascript</p>"
        "</body>"
        "</html>"
    )
    interactive.write_text(interactive_content)

    resources_parent_dir.mkdir(exist_ok=True)
    unused_resources_dir.mkdir()

    image_src1 = original_resources_dir / "image_src1.svg"
    image_src2 = original_resources_dir / "image_src2.svg"
    image_unused = original_resources_dir / "image_unused.svg"

    # libmagic yields image/svg without the xml declaration
    image_src1_content = (
        "<?xml version=1.0 ?>"
        '<svg height="30" width="120">'
        '<text x="0" y="15" fill="red">'
        "checksum me!"
        "</text>"
        "</svg>"
    )
    image_src1_sha1_expected = "527617b308327b8773c5105edc8c28bcbbe62553"
    image_src1_md5_expected = "420c64c8dbe981f216989328f9ad97e7"
    image_src1.write_text(image_src1_content)
    image_src1_meta = f"{image_src1_sha1_expected}.json"

    image_src2_content = (
        "<?xml version=1.0 ?>"
        '<svg height="50" width="210">'
        '<text x="0" y="40" fill="red">'
        "checksum me too!"
        "</text>"
        "</svg>"
    )
    image_src2_sha1_expected = "1a95842a832f7129e3a579507e0a6599d820ad51"
    image_src2_md5_expected = "1cec302b44e4297bf7bf1f03dde3e48b"
    image_src2.write_text(image_src2_content)
    image_src2_meta = f"{image_src2_sha1_expected}.json"

    # libmagic yields image/svg without the xml declaration
    image_unused_content = (
        "<?xml version=1.0 ?>"
        '<svg height="30" width="120">'
        '<text x="0" y="15" fill="red">'
        "nope."
        "</text>"
        "</svg>"
    )
    image_unused.write_text(image_unused_content)

    module_0001_dir = book_dir / "m00001"
    module_0001_dir.mkdir()
    module_00001 = book_dir / "m00001/index.cnxml"
    module_00001_content = (
        '<document xmlns="http://cnx.rice.edu/cnxml">'
        "<content>"
        '<image src="../../media/image_src1.svg"/>'
        '<image src="../../media/image_missing.jpg"/>'
        '<image src="../../media/image_src1.svg"/>'
        '<image src="../../media/image_src2.svg"/>'
        '<iframe src="../../media/interactive/index.xhtml"/>'
        "</content>"
        "</document>"
    )
    module_00001.write_text(module_00001_content)

    mocker.patch(
        "sys.argv",
        ["", book_dir, original_resources_dir, resources_parent_dir, commit_sha],
    )
    fetch_map_resources.main()

    assert json.load((initial_resources_dir / image_src1_meta).open()) == {
        "height": 30,
        "mime_type": "image/svg+xml",
        "original_name": "image_src1.svg",
        # AWS needs the MD5 quoted inside the string json value.
        # Despite looking like a mistake, this is correct behavior.
        "s3_md5": f'"{image_src1_md5_expected}"',
        "sha1": image_src1_sha1_expected,
        "width": 120,
    }
    assert json.load((initial_resources_dir / image_src2_meta).open()) == {
        "height": 50,
        "mime_type": "image/svg+xml",
        "original_name": "image_src2.svg",
        # AWS needs the MD5 quoted inside the string json value.
        # Despite looking like a mistake, this is correct behavior.
        "s3_md5": f'"{image_src2_md5_expected}"',
        "sha1": image_src2_sha1_expected,
        "width": 210,
    }
    assert set(file.name for file in initial_resources_dir.glob("**/*")) == set(
        [
            image_src2_sha1_expected,
            image_src2_meta,
            image_src1_sha1_expected,
            image_src1_meta,
            commit_sha,
            "interactive",
            "index.xhtml",
        ]
    )
    tree = etree.parse(str(module_00001))
    expected = (
        f'<document xmlns="http://cnx.rice.edu/cnxml">'
        f"<content>"
        f'<image src="../{dom_resources_dir}/{image_src1_sha1_expected}"/>'
        f'<image src="../../media/image_missing.jpg"/>'
        f'<image src="../{dom_resources_dir}/{image_src1_sha1_expected}"/>'
        f'<image src="../{dom_resources_dir}/{image_src2_sha1_expected}"/>'
        f'<iframe src="../{dom_resources_dir}/{commit_sha}/interactive/index.xhtml"/>'
        f"</content>"
        f"</document>"
    )
    assert etree.tostring(tree, encoding="utf8") == expected.encode("utf8")

    assert initial_resources_dir.is_dir()


def test_fetch_map_resources_with_env_variable(tmp_path, mocker):
    """Test fetch-map-resources script with environment variable set"""
    os.environ["IO_INITIAL_RESOURCES"] = "/whateverxyz/initial-resources"
    os.environ["IO_RESOURCES"] = "/whateverxyz/myresources"
    # function get_resource_dir_name_env should parse the last part of these environment variables out

    try:
        book_dir = tmp_path / "book_slug/fetched-book-group/raw/modules"
        original_resources_dir = tmp_path / "book_slug/fetched-book-group/raw/media"
        original_interactive_dir = (
            tmp_path / "book_slug/fetched-book-group/raw/media/interactive"
        )
        resources_parent_dir = tmp_path / "book_slug"
        initial_resources_dir = resources_parent_dir / "initial-resources"
        dom_resources_dir = "myresources"
        unused_resources_dir = tmp_path / "unused-resources"
        commit_sha = "0000000"

        book_dir.mkdir(parents=True)
        original_resources_dir.mkdir(parents=True)
        original_interactive_dir.mkdir(parents=True)

        interactive = original_interactive_dir / "index.xhtml"
        interactive_content = (
            "<!DOCTYPE html>"
            '<html xmlns="http://www.w3.org/1999/xhtml" lang="en-US">'
            "<body>"
            "<p>Hello! I am an interactive. I should eventually have CSS and javascript</p>"
            "</body>"
            "</html>"
        )
        interactive.write_text(interactive_content)

        resources_parent_dir.mkdir(exist_ok=True)
        unused_resources_dir.mkdir()

        image_src1 = original_resources_dir / "image_src1.svg"
        image_src2 = original_resources_dir / "image_src2.svg"
        image_unused = original_resources_dir / "image_unused.svg"

        # libmagic yields image/svg without the xml declaration
        image_src1_content = (
            "<?xml version=1.0 ?>"
            '<svg height="30" width="120">'
            '<text x="0" y="15" fill="red">'
            "checksum me!"
            "</text>"
            "</svg>"
        )
        image_src1_sha1_expected = "527617b308327b8773c5105edc8c28bcbbe62553"
        image_src1_md5_expected = "420c64c8dbe981f216989328f9ad97e7"
        image_src1.write_text(image_src1_content)
        image_src1_meta = f"{image_src1_sha1_expected}.json"

        image_src2_content = (
            "<?xml version=1.0 ?>"
            '<svg height="50" width="210">'
            '<text x="0" y="40" fill="red">'
            "checksum me too!"
            "</text>"
            "</svg>"
        )
        image_src2_sha1_expected = "1a95842a832f7129e3a579507e0a6599d820ad51"
        image_src2_md5_expected = "1cec302b44e4297bf7bf1f03dde3e48b"
        image_src2.write_text(image_src2_content)
        image_src2_meta = f"{image_src2_sha1_expected}.json"

        # libmagic yields image/svg without the xml declaration
        image_unused_content = (
            "<?xml version=1.0 ?>"
            '<svg height="30" width="120">'
            '<text x="0" y="15" fill="red">'
            "nope."
            "</text>"
            "</svg>"
        )
        image_unused.write_text(image_unused_content)

        module_0001_dir = book_dir / "m00001"
        module_0001_dir.mkdir()
        module_00001 = book_dir / "m00001/index.cnxml"
        module_00001_content = (
            '<document xmlns="http://cnx.rice.edu/cnxml">'
            "<content>"
            '<image src="../../media/image_src1.svg"/>'
            '<image src="../../media/image_missing.jpg"/>'
            '<image src="../../media/image_src1.svg"/>'
            '<image src="../../media/image_src2.svg"/>'
            '<iframe src="../../media/interactive/index.xhtml"/>'
            "</content>"
            "</document>"
        )
        module_00001.write_text(module_00001_content)

        mocker.patch(
            "sys.argv",
            ["", book_dir, original_resources_dir, resources_parent_dir, commit_sha],
        )
        fetch_map_resources.main()

        assert json.load((initial_resources_dir / image_src1_meta).open()) == {
            "height": 30,
            "mime_type": "image/svg+xml",
            "original_name": "image_src1.svg",
            # AWS needs the MD5 quoted inside the string json value.
            # Despite looking like a mistake, this is correct behavior.
            "s3_md5": f'"{image_src1_md5_expected}"',
            "sha1": image_src1_sha1_expected,
            "width": 120,
        }
        assert json.load((initial_resources_dir / image_src2_meta).open()) == {
            "height": 50,
            "mime_type": "image/svg+xml",
            "original_name": "image_src2.svg",
            # AWS needs the MD5 quoted inside the string json value.
            # Despite looking like a mistake, this is correct behavior.
            "s3_md5": f'"{image_src2_md5_expected}"',
            "sha1": image_src2_sha1_expected,
            "width": 210,
        }
        assert set(file.name for file in initial_resources_dir.glob("**/*")) == set(
            [
                image_src2_sha1_expected,
                image_src2_meta,
                image_src1_sha1_expected,
                image_src1_meta,
                commit_sha,
                "interactive",
                "index.xhtml",
            ]
        )
        tree = etree.parse(str(module_00001))
        expected = (
            f'<document xmlns="http://cnx.rice.edu/cnxml">'
            f"<content>"
            f'<image src="../{dom_resources_dir}/{image_src1_sha1_expected}"/>'
            f'<image src="../../media/image_missing.jpg"/>'
            f'<image src="../{dom_resources_dir}/{image_src1_sha1_expected}"/>'
            f'<image src="../{dom_resources_dir}/{image_src2_sha1_expected}"/>'
            f'<iframe src="../{dom_resources_dir}/{commit_sha}/interactive/index.xhtml"/>'
            f"</content>"
            f"</document>"
        )
        assert etree.tostring(tree, encoding="utf8") == expected.encode("utf8")

        assert initial_resources_dir.is_dir()
    finally:
        del os.environ["IO_INITIAL_RESOURCES"]
        del os.environ["IO_RESOURCES"]


def test_download_exercise_images(tmp_path, mocker):
    """Test download exercise images script"""
    assembled_dir = tmp_path / "assembled"
    output_dir = tmp_path / "downloaded_exercise"
    resources_dir = tmp_path / "resources_xyz"

    assembled_dir.mkdir(parents=True)
    output_dir.mkdir(parents=True)
    resources_dir.mkdir(parents=True)

    assembled1 = assembled_dir / "assembled1.xhtml"
    injected_exercise_content = (
        "<!DOCTYPE html>"
        '<html xmlns="http://www.w3.org/1999/xhtml" lang="en-US">'
        "<body>"
        "<p>Hello! I have an injected exercise with an image on the internet.</p>"
        '<img src="../resources/testx" />'
        '<img src="http://127.0.0.1:9999/test.jpg" />'
        '<img src="../resources/testy" />'
        "</body>"
        "</html>"
    )
    assembled1.write_text(injected_exercise_content)

    output1 = output_dir / "output1.xhtml"

    # start a local simple http server which emulates serving a JPEG file
    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 9999), MockJpegHTTPRequestHandler
    )
    with server:
        server_thread = threading.Thread(target=server.serve_forever)
        server_thread.daemon = True
        server_thread.start()
        try:
            download_exercise_images.fetch_and_replace_external_exercise_images(
                resources_dir, str(assembled1), str(output1)
            )
        finally:
            server.shutdown()
    # check the image is downloaded and file name and content is correct
    downloaded_image = resources_dir / SHA1_SMALL_JPEG
    assert Path.is_file(downloaded_image)
    assert downloaded_image.read_bytes() == bytes(SMALL_JPEG)
    # check image metadata generated is correct
    json_metadata_image = resources_dir / (SHA1_SMALL_JPEG + ".json")
    assert Path.is_file(json_metadata_image)
    image_data = json.loads(json_metadata_image.read_text())
    assert image_data.get("original_name") == "http://127.0.0.1:9999/test.jpg"
    assert image_data.get("mime_type") == "image/jpeg"
    assert image_data.get("s3_md5") == '"558fa6a761ed5046dfe759967c9422d2"'
    assert image_data.get("sha1") == SHA1_SMALL_JPEG
    assert image_data.get("width") == 1
    assert image_data.get("height") == 1
    # check the final xhtml file points in the DOM to ../resources
    doc = etree.parse(str(output1))
    count = -1
    for node in doc.xpath(
        "//x:img[@src]",
        namespaces={"x": "http://www.w3.org/1999/xhtml"},
    ):
        count = count + 1
        if count == 0:
            assert node.get("src") == "../resources/testx"
        elif count == 1:
            assert node.get("src") == "../resources/" + SHA1_SMALL_JPEG
        else:
            assert node.get("src") == "../resources/testy"

    # some more tests with more images

    assembled2 = assembled_dir / "assembled2.xhtml"
    injected_exercise_content = (
        "<!DOCTYPE html>"
        '<html xmlns="http://www.w3.org/1999/xhtml" lang="en-US">'
        "<body>"
        "<p>Hello! I have an injected exercise with an image on the internet.</p>"
        '<img src="../resources/testx" />'
        '<img src="http://127.0.0.1:9998/test.jpg" />'
        '<img src="../resources/testy" />'
        "<div><div>"
        '<img src="http://127.0.0.1:9998/test_jpeg_colorspace/cmyk.jpg" />'
        "</div>"
        '<img src="../resources/testz" />'
        "</div>"
        '<img src="http://127.0.0.1:9998/test_jpeg_colorspace/original_public_domain.png" />'
        '<img src="http://127.0.0.1:9998/test_jpeg_colorspace/rgb.jpg" />'
        "</body>"
        "</html>"
    )
    assembled2.write_text(injected_exercise_content)

    output2 = output_dir / "output2.xhtml"
    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 9998), MockJpegHTTPRequestHandler
    )
    with server:
        server_thread = threading.Thread(target=server.serve_forever)
        server_thread.daemon = True
        server_thread.start()
        try:
            download_exercise_images.fetch_and_replace_external_exercise_images(
                resources_dir, str(assembled2), str(output2)
            )
        finally:
            server.shutdown()

    SHA1_CMYK = "7a3aeeef73945e2319d7274e3e736e1cdc621b7b"
    SHA1_ORIGINAL = "229ecf98eb35249ad761e4038bccc67862901812"
    SHA1_RGB = "3177dfe606cfacaa664257b65778dd0cc7f09215"

    downloaded_image = resources_dir / SHA1_SMALL_JPEG
    assert Path.is_file(downloaded_image)
    assert downloaded_image.read_bytes() == bytes(SMALL_JPEG)

    downloaded_image = resources_dir / SHA1_CMYK
    assert Path.is_file(downloaded_image)

    downloaded_image = resources_dir / SHA1_ORIGINAL
    assert Path.is_file(downloaded_image)

    downloaded_image = resources_dir / SHA1_RGB
    assert Path.is_file(downloaded_image)

    # check image metadata generated is correct
    json_metadata_image = resources_dir / (SHA1_SMALL_JPEG + ".json")
    assert Path.is_file(json_metadata_image)
    image_data = json.loads(json_metadata_image.read_text())
    assert image_data.get("original_name") == "http://127.0.0.1:9998/test.jpg"
    assert image_data.get("mime_type") == "image/jpeg"
    assert image_data.get("s3_md5") == '"558fa6a761ed5046dfe759967c9422d2"'
    assert image_data.get("sha1") == SHA1_SMALL_JPEG
    assert image_data.get("width") == 1
    assert image_data.get("height") == 1

    json_metadata_image = resources_dir / (SHA1_CMYK + ".json")
    assert Path.is_file(json_metadata_image)
    image_data = json.loads(json_metadata_image.read_text())
    assert (
        image_data.get("original_name")
        == "http://127.0.0.1:9998/test_jpeg_colorspace/cmyk.jpg"
    )
    assert image_data.get("mime_type") == "image/jpeg"
    assert image_data.get("s3_md5") == '"227616b605949ee33ede48ca329563bd"'
    assert image_data.get("sha1") == SHA1_CMYK
    assert image_data.get("width") == 1680
    assert image_data.get("height") == 1050

    json_metadata_image = resources_dir / (SHA1_ORIGINAL + ".json")
    assert Path.is_file(json_metadata_image)
    image_data = json.loads(json_metadata_image.read_text())
    assert (
        image_data.get("original_name")
        == "http://127.0.0.1:9998/test_jpeg_colorspace/original_public_domain.png"
    )
    assert image_data.get("mime_type") == "image/png"
    assert image_data.get("s3_md5") == '"aaeb2fd09a2d6762835964291e0448b2"'
    assert image_data.get("sha1") == SHA1_ORIGINAL
    assert image_data.get("width") == 1728
    assert image_data.get("height") == 1080

    json_metadata_image = resources_dir / (SHA1_RGB + ".json")
    assert Path.is_file(json_metadata_image)
    image_data = json.loads(json_metadata_image.read_text())
    assert (
        image_data.get("original_name")
        == "http://127.0.0.1:9998/test_jpeg_colorspace/rgb.jpg"
    )
    assert image_data.get("mime_type") == "image/jpeg"
    assert image_data.get("s3_md5") == '"7a60945c5bebe815c25d91baf35dc79f"'
    assert image_data.get("sha1") == SHA1_RGB
    assert image_data.get("width") == 1728
    assert image_data.get("height") == 1080

    # check the final xhtml file points in the DOM to ../resources
    doc = etree.parse(str(output1))
    count = -1
    for node in doc.xpath(
        "//x:img[@src]",
        namespaces={"x": "http://www.w3.org/1999/xhtml"},
    ):
        count = count + 1
        if count == 0:
            assert node.get("src") == "../resources/testx"
        elif count == 1:
            assert node.get("src") == "../resources/" + SHA1_SMALL_JPEG
        elif count == 2:
            assert node.get("src") == "../resources/testy"
        elif count == 3:
            assert node.get("src") == "../resources/" + SHA1_CMYK
        elif count == 4:
            assert node.get("src") == "../resources/testz"
        elif count == 5:
            assert node.get("src") == "../resources/" + SHA1_ORIGINAL
        else:
            assert node.get("src") == "../resources/" + SHA1_RGB


def test_link_single(tmp_path, mocker):
    """Test link-single script"""
    baked_dir = tmp_path / "baked-book-group"
    baked_dir.mkdir()
    baked_meta_dir = tmp_path / "baked-book-metadata-group"
    baked_meta_dir.mkdir()
    source_book_slug = "book1"
    linked_xhtml = tmp_path / "book1.linked.xhtml"

    book1_baked_content = """
        <html xmlns="http://www.w3.org/1999/xhtml" lang="en">
        <body itemscope="itemscope" itemtype="http://schema.org/Book">
        <div data-type="metadata" style="display: none;">
        <h1 data-type="document-title" itemprop="name">Book1</h1>
        <span data-type="slug" data-value="book1"></span>
        <span data-type="cnx-archive-uri"
            data-value="1ba7e813-2d8a-4b73-87a1-876cfb5e7b58@version"></span>
        </div>
        <nav id="toc">
        <ol>
        <li cnx-archive-uri="9f049b16-15e9-4725-8c8b-4908a3e2be5e@">
        <a href="">Page1</a>
        </li>
        <li cnx-archive-uri="cffe96ff-cab6-453c-9996-ed6abe5d9b13@">
        <a href="">Page2</a>
        </li>
        <li cnx-archive-uri="composite-page-1">
        <a href="">
        </a>
        </li>
        <li cnx-archive-uri="composite-page-2">
        <a href="">
        </a>
        </li>
        <li cnx-archive-uri="composite-page-3">
        <a href="">
        </a>
        </li>
        </ol>
        </nav>
        <div>
            <a data-check-rex-link="true" data-needs-rex-link="true">LINK 1</a>
            <iframe src="https://outside-the-page.com"><!-- no-selfclose --></iframe>
        </div>
        <div data-type="page" id="9f049b16-15e9-4725-8c8b-4908a3e2be5e">
        <div data-type="metadata" style="display: none;">
        <h1 data-type="document-title" itemprop="name">Page1</h1>
        <span data-type="canonical-book-uuid" data-value="1ba7e813-2d8a-4b73-87a1-876cfb5e7b58"/>
        </div>
        <a data-check-rex-link="true" data-needs-rex-link="true">LINK 1</a>
        <p><a id="l1"
            href="/contents/4aa9351c-019f-4c06-bb40-d58262ea7ec7"
            >Inter-book module link</a></p>
        <p><a id="l2"
            href="/contents/2e51553f-fde8-43a3-8191-fd8b493a6cfa#foobar"
            >Inter-book module link with fragment</a></p>
        </div>
        <div data-type="page" id="cffe96ff-cab6-453c-9996-ed6abe5d9b13e">
        <div data-type="metadata" style="display: none;">
        <h1 data-type="document-title" itemprop="name">Page2</h1>
        <span data-type="canonical-book-uuid" data-value="1ba7e813-2d8a-4b73-87a1-876cfb5e7b58"/>
        <a data-check-rex-link="true" data-needs-rex-link="true">LINK 2</a>
        </div>
        <p><a id="l3"
            href="/contents/9f049b16-15e9-4725-8c8b-4908a3e2be5e"
            >Intra-book module link</a></p>
        </div>
        <div class="os-eob os-index-container" data-type="composite-page" data-uuid-key="index" id="composite-page-1" data-book-content="true">
            <h1 data-type="document-title">
                <span class="os-text">Index</span>
            </h1>
            <div data-type="metadata" style="display: none;">
                <h1 data-type="document-title" itemprop="name">Index</h1>
                <span data-type="revised" data-value="2025-05-21T14:35:53+00:00"/><span data-type="slug" data-value="algebra-1"/><div class="permissions">
                    <p class="license">
                    Licensed:
                    <a href="https://creativecommons.org/licenses/by-nc-sa/4.0/" itemprop="dc:license,lrmi:useRightsURL" data-type="license" target="_blank" rel="noopener nofollow">Creative Commons Attribution-NonCommercial-ShareAlike License</a>
                    </p>
                </div>
            </div>
            <div class="os-has-iframe os-has-link" data-type="switch">
                <a class="os-is-link" href="/404" data-check-rex-link="true" data-needs-rex-link="true" target="_blank" rel="noopener nofollow" data-media="print">Access multimedia content</a>
                <iframe width="660" height="371.4" src="https://example.com" data-sm="./modules/m00033/index.cnxml:13:9" class="os-is-iframe" data-media="screen"><!-- no-selfclose --></iframe>
            </div>
        </div>
        <div class="os-eob os-index-container" data-type="composite-page" data-uuid-key="index" id="composite-page-2" data-book-content="true">
            <h1 data-type="document-title">
                <span class="os-text">Index</span>
            </h1>
            <div data-type="metadata" style="display: none;">
                <h1 data-type="document-title" itemprop="name">Index</h1>
                <span data-type="revised" data-value="2025-05-21T14:35:53+00:00"/><span data-type="slug" data-value="algebra-1"/><div class="permissions">
                    <p class="license">
                    Licensed:
                    <a href="https://creativecommons.org/licenses/by-nc-sa/4.0/" itemprop="dc:license,lrmi:useRightsURL" data-type="license" target="_blank" rel="noopener nofollow">Creative Commons Attribution-NonCommercial-ShareAlike License</a>
                    </p>
                </div>
            </div>
            <div class="os-has-iframe os-has-link" data-type="switch">
                <a class="os-is-link" href="/404" data-check-rex-link="true" data-needs-rex-link="true" target="_blank" rel="noopener nofollow" data-media="print">Access multimedia content</a>
                <iframe width="660" height="371.4" src="https://edge-case-shared-composite-page-uuid.com" data-sm="./modules/m00033/index.cnxml:13:9" class="os-is-iframe" data-media="screen"><!-- no-selfclose --></iframe>
            </div>
        </div>
        <div class="os-eob os-index-container" data-type="composite-page" data-uuid-key="not-index" id="composite-page-3" data-book-content="true">
            <h1 data-type="document-title">
                <span class="os-text">Not Index</span>
            </h1>
            <div data-type="metadata" style="display: none;">
                <h1 data-type="document-title" itemprop="name">Not Index</h1>
                <span data-type="revised" data-value="2025-05-21T14:35:53+00:00"/><span data-type="slug" data-value="algebra-1"/><div class="permissions">
                    <p class="license">
                    Licensed:
                    <a href="https://creativecommons.org/licenses/by-nc-sa/4.0/" itemprop="dc:license,lrmi:useRightsURL" data-type="license" target="_blank" rel="noopener nofollow">Creative Commons Attribution-NonCommercial-ShareAlike License</a>
                    </p>
                </div>
            </div>
            <div class="os-has-iframe os-has-link" data-type="switch">
                <a class="os-is-link" href="/404" data-check-rex-link="true" data-needs-rex-link="true" target="_blank" rel="noopener nofollow" data-media="print">Access multimedia content</a>
                <iframe width="660" height="371.4" src="https://failed-to-resolve-composite-page-slug.com" data-sm="./modules/m00033/index.cnxml:13:9" class="os-is-iframe" data-media="screen"><!-- no-selfclose --></iframe>
            </div>
        </div>
        </body>
        </html>
    """
    book1_baked_meta_content = {
        "1ba7e813-2d8a-4b73-87a1-876cfb5e7b58@version": {
            "id": "1ba7e813-2d8a-4b73-87a1-876cfb5e7b58",
            "slug": "book1",
            "tree": {
                "id": "1ba7e813-2d8a-4b73-87a1-876cfb5e7b58@version",
                "slug": "book1",
                "contents": [
                    {
                        "id": "9f049b16-15e9-4725-8c8b-4908a3e2be5e@",
                        "slug": "book1-page1",
                    },
                    {
                        "id": "cffe96ff-cab6-453c-9996-ed6abe5d9b13e@",
                        "slug": "book1-page2",
                    },
                    {
                        "id": "459ec6c7-761f-532c-942b-d66d3e0f5fc4@",
                        "slug": "index"
                    }
                ],
            },
        }
    }
    book1_baked = baked_dir / "book1.baked.xhtml"
    book1_baked_meta = baked_meta_dir / "book1.baked-metadata.json"
    book1_baked.write_text(book1_baked_content)
    book1_baked_meta.write_text(json.dumps(book1_baked_meta_content))

    book2_baked_content = """
        <html xmlns="http://www.w3.org/1999/xhtml" lang="en">
        <body itemscope="itemscope" itemtype="http://schema.org/Book">
        <div data-type="metadata" style="display: none;">
        <h1 data-type="document-title" itemprop="name">Book2</h1>
        <span data-type="slug" data-value="book2"></span>
        <span data-type="cnx-archive-uri"
            data-value="3c321f43-1da5-4c7b-91d1-abca2dd8ab8f@version"></span>
        </div>
        <nav id="toc">
        <ol>
        <li cnx-archive-uri="4aa9351c-019f-4c06-bb40-d58262ea7ec7@">
        <a href="">Page1</a>
        </li>
        <li cnx-archive-uri="2e51553f-fde8-43a3-8191-fd8b493a6cfa@">
        <a href="">Page2</a>
        </li>
        </ol>
        </nav>
        <div data-type="page" id="4aa9351c-019f-4c06-bb40-d58262ea7ec7">
        <div data-type="metadata" style="display: none;">
        <h1 data-type="document-title" itemprop="name">Page1</h1>
        <span data-type="canonical-book-uuid" data-value="3c321f43-1da5-4c7b-91d1-abca2dd8ab8f"/>
        </div>
        </div>
        <div data-type="page" id="2e51553f-fde8-43a3-8191-fd8b493a6cfa">
        <div data-type="metadata" style="display: none;">
        <h1 data-type="document-title" itemprop="name">Page2</h1>
        <span data-type="canonical-book-uuid" data-value="3c321f43-1da5-4c7b-91d1-abca2dd8ab8f"/>
        </div>
        </div>
        </body>
        </html>
    """
    book2_baked_meta_content = {
        "3c321f43-1da5-4c7b-91d1-abca2dd8ab8f@version": {
            "id": "3c321f43-1da5-4c7b-91d1-abca2dd8ab8f",
            "slug": "book2",
            "tree": {
                "id": "3c321f43-1da5-4c7b-91d1-abca2dd8ab8f@version",
                "slug": "book2",
                "contents": [
                    {
                        "id": "4aa9351c-019f-4c06-bb40-d58262ea7ec7@",
                        "slug": "book2-page1",
                    },
                    {
                        "id": "2e51553f-fde8-43a3-8191-fd8b493a6cfa@",
                        "slug": "book2-page2",
                    },
                ],
            },
        }
    }
    book2_baked = baked_dir / "book2.baked.xhtml"
    book2_baked_meta = baked_meta_dir / "book2.baked-metadata.json"
    book2_baked.write_text(book2_baked_content)
    book2_baked_meta.write_text(json.dumps(book2_baked_meta_content))

    mocker.patch(
        "sys.argv",
        [
            "",
            str(baked_dir),
            str(baked_meta_dir),
            source_book_slug,
            str(linked_xhtml),
            str("testversion"),
        ],
    )
    link_single.main()

    expected_links = [
        [
            ("id", "l1"),
            (
                "href",
                "./3c321f43-1da5-4c7b-91d1-abca2dd8ab8f@testversion:4aa9351c-019f-4c06-bb40-d58262ea7ec7.xhtml",
            ),
            ("data-book-uuid", "3c321f43-1da5-4c7b-91d1-abca2dd8ab8f"),
            ("data-book-slug", "book2"),
            ("data-page-slug", "book2-page1"),
        ],
        [
            ("id", "l2"),
            (
                "href",
                "./3c321f43-1da5-4c7b-91d1-abca2dd8ab8f@testversion:"
                "2e51553f-fde8-43a3-8191-fd8b493a6cfa.xhtml#foobar",
            ),
            ("data-book-uuid", "3c321f43-1da5-4c7b-91d1-abca2dd8ab8f"),
            ("data-book-slug", "book2"),
            ("data-page-slug", "book2-page2"),
        ],
        [("id", "l3"), ("href", "/contents/9f049b16-15e9-4725-8c8b-4908a3e2be5e")],
    ]

    tree = etree.parse(str(linked_xhtml))

    parsed_links = tree.xpath(
        '//x:a[@href and starts-with(@href, "/contents/") or starts-with(@href, "./")]',
        namespaces={"x": "http://www.w3.org/1999/xhtml"},
    )

    check_links = [link.items() for link in parsed_links]

    assert check_links == expected_links
    # GIVEN: Anchors marked to be updated with rex links
    rex_links = tree.xpath(
        '//x:a[@data-check-rex-link = "true"]',
        namespaces={"x": "http://www.w3.org/1999/xhtml"},
    )
    # WHEN: The links are updated
    # THEN: 1. Their href changes
    #       2. The marker attribute is removed
    #       3. Their text is unchanged (this text may be localized)
    #       4. Other attributes are unchanged
    check_links = [list(link.items()) + [('text', link.text)] for link in rex_links]
    expected_links = [
        [
            ('data-check-rex-link', 'true'),
            ('href', 'https://outside-the-page.com'),
            ('text', 'LINK 1'),
        ],
        [
            ('data-check-rex-link', 'true'),
            ('href', 'http://openstax.org/books/book1/pages/book1-page1'),
            ('text', 'LINK 1'),
        ],
        [
            ('data-check-rex-link', 'true'),
            ('href', 'http://openstax.org/books/book1/pages/book1-page2'),
            ('text', 'LINK 2'),
        ],
        [
            ('class', 'os-is-link'),
            ('href', 'http://openstax.org/books/book1/pages/index'),
            ('data-check-rex-link', 'true'),
            ('target', '_blank'),
            ('rel', 'noopener nofollow'),
            ('data-media', 'print'),
            ('text', 'Access multimedia content'),
        ],
        [
            # This edge case occurs when two composite pages have the same
            # uuid-key. In such a case, they have the same uuid (RIP)
            ('class', 'os-is-link'),
            ('href', 'https://edge-case-shared-composite-page-uuid.com'),
            ('data-check-rex-link', 'true'),
            ('target', '_blank'),
            ('rel', 'noopener nofollow'),
            ('data-media', 'print'),
            ('text', 'Access multimedia content'),
        ],
        [
            ('class', 'os-is-link'),
            ('href', 'https://failed-to-resolve-composite-page-slug.com'),
            ('data-check-rex-link', 'true'),
            ('target', '_blank'),
            ('rel', 'noopener nofollow'),
            ('data-media', 'print'),
            ('text', 'Access multimedia content'),
        ]
    ]
    assert check_links == expected_links


def test_link_single_rex_links_use_source_book(tmp_path, mocker):
    """Rex links point to the book being linked, even when its first page is
    shared with (and canonical to) another book in the bundle"""
    baked_dir = tmp_path / "baked-book-group"
    baked_dir.mkdir()
    baked_meta_dir = tmp_path / "baked-book-metadata-group"
    baked_meta_dir.mkdir()
    linked_xhtml = tmp_path / "book1.linked.xhtml"

    book1_uuid = "1ba7e813-2d8a-4b73-87a1-876cfb5e7b58"
    book2_uuid = "3c321f43-1da5-4c7b-91d1-abca2dd8ab8f"
    shared_page = "9f049b16-15e9-4725-8c8b-4908a3e2be5e"
    book1_page = "cffe96ff-cab6-453c-9996-ed6abe5d9b13"

    def page(page_id, canonical_uuid, link_text=None):
        link = (
            f'<a data-check-rex-link="true" data-needs-rex-link="true">'
            f'{link_text}</a>'
            if link_text else ""
        )
        return f"""
        <div data-type="page" id="{page_id}">
        <div data-type="metadata" style="display: none;">
        <h1 data-type="document-title" itemprop="name">Page</h1>
        <span data-type="canonical-book-uuid" data-value="{canonical_uuid}"/>
        </div>
        {link}
        </div>
        """

    def book(slug, uuid, page_ids, pages):
        toc = "".join(
            f'<li cnx-archive-uri="{page_id}@"><a href="">Page</a></li>'
            for page_id in page_ids
        )
        return f"""
        <html xmlns="http://www.w3.org/1999/xhtml" lang="en">
        <body itemscope="itemscope" itemtype="http://schema.org/Book">
        <div data-type="metadata" style="display: none;">
        <h1 data-type="document-title" itemprop="name">{slug}</h1>
        <span data-type="slug" data-value="{slug}"></span>
        <span data-type="cnx-archive-uri" data-value="{uuid}@version"></span>
        </div>
        <nav id="toc"><ol>{toc}</ol></nav>
        {pages}
        </body>
        </html>
        """

    def meta(slug, uuid, page_slugs):
        return {
            f"{uuid}@version": {
                "id": uuid,
                "slug": slug,
                "tree": {
                    "id": f"{uuid}@version",
                    "slug": slug,
                    "contents": [
                        {"id": f"{page_id}@", "slug": page_slug}
                        for page_id, page_slug in page_slugs.items()
                    ],
                },
            }
        }

    # GIVEN: book1's first page is shared with book2 and canonical to book2
    (baked_dir / "book1.baked.xhtml").write_text(book(
        "book1", book1_uuid, [shared_page, book1_page],
        page(shared_page, book2_uuid, "SHARED")
        + page(book1_page, book1_uuid, "OWN"),
    ))
    (baked_meta_dir / "book1.baked-metadata.json").write_text(json.dumps(
        meta("book1", book1_uuid, {
            shared_page: "book1-shared-page", book1_page: "book1-own-page",
        })
    ))
    (baked_dir / "book2.baked.xhtml").write_text(book(
        "book2", book2_uuid, [shared_page], page(shared_page, book2_uuid),
    ))
    (baked_meta_dir / "book2.baked-metadata.json").write_text(json.dumps(
        meta("book2", book2_uuid, {shared_page: "book2-shared-page"})
    ))

    mocker.patch(
        "sys.argv",
        [
            "",
            str(baked_dir),
            str(baked_meta_dir),
            "book1",
            str(linked_xhtml),
            "testversion",
        ],
    )
    # WHEN: book1 is linked
    link_single.main()

    # THEN: every rex link points to book1, including the shared page's
    tree = etree.parse(str(linked_xhtml))
    rex_links = tree.xpath(
        '//x:a[@data-check-rex-link = "true"]',
        namespaces={"x": "http://www.w3.org/1999/xhtml"},
    )
    assert [(link.text, link.get("href")) for link in rex_links] == [
        ("SHARED", "http://openstax.org/books/book1/pages/book1-shared-page"),
        ("OWN", "http://openstax.org/books/book1/pages/book1-own-page"),
    ]
    assert not tree.xpath('//*[@data-needs-rex-link]')


def test_link_single_with_flag(tmp_path, mocker):
    """Test link-single script"""
    baked_dir = tmp_path / "baked-book-group"
    baked_dir.mkdir()
    baked_meta_dir = tmp_path / "baked-book-metadata-group"
    baked_meta_dir.mkdir()
    source_book_slug = "book1"
    linked_xhtml = tmp_path / "book1.linked.xhtml"

    book1_baked_content = """
        <html xmlns="http://www.w3.org/1999/xhtml" lang="en">
        <body itemscope="itemscope" itemtype="http://schema.org/Book">
        <div data-type="metadata" style="display: none;">
        <h1 data-type="document-title" itemprop="name">Book1</h1>
        <span data-type="slug" data-value="book1"></span>
        <span data-type="cnx-archive-uri"
            data-value="1ba7e813-2d8a-4b73-87a1-876cfb5e7b58@version"></span>
        </div>
        <nav id="toc">
        <ol>
        <li cnx-archive-uri="9f049b16-15e9-4725-8c8b-4908a3e2be5e@">
        <a href="">Page1</a>
        </li>
        <li cnx-archive-uri="cffe96ff-cab6-453c-9996-ed6abe5d9b13@">
        <a href="">Page2</a>
        </li>
        <li cnx-archive-uri="cea7795c-c138-4356-a221-f5eed5ad1adc@">
        <a href="">Page3</a>
        </li>
        </ol>
        </nav>
        <div data-type="page" id="9f049b16-15e9-4725-8c8b-4908a3e2be5e">
        <div data-type="metadata" style="display: none;">
        <h1 data-type="document-title" itemprop="name">Page1</h1>
        <span data-type="canonical-book-uuid" data-value="1ba7e813-2d8a-4b73-87a1-876cfb5e7b58"/>
        </div>
        <p><a id="l1"
            href="/contents/4aa9351c-019f-4c06-bb40-d58262ea7ec7"
            >Inter-book module link</a></p>
        <p><a id="l2"
            href="/contents/2e51553f-fde8-43a3-8191-fd8b493a6cfa#foobar"
            >Inter-book module link with fragment</a></p>
        </div>
        <div data-type="page" id="cffe96ff-cab6-453c-9996-ed6abe5d9b13e">
        <div data-type="metadata" style="display: none;">
        <h1 data-type="document-title" itemprop="name">Page2</h1>
        <span data-type="canonical-book-uuid" data-value="1ba7e813-2d8a-4b73-87a1-876cfb5e7b58"/>
        </div>
        <p><a id="l3"
            href="/contents/9f049b16-15e9-4725-8c8b-4908a3e2be5e"
            >Intra-book module link</a></p>
        <p><a id="l4"
            href="/contents/cea7795c-c138-4356-a221-f5eed5ad1adc"
            >Intra-book module link for shared page with outside canonical</a></p>
        </div>
        <div data-type="page" id="cea7795c-c138-4356-a221-f5eed5ad1adc">
        <div data-type="metadata" style="display: none;">
        <h1 data-type="document-title" itemprop="name">Page3</h1>
        <span data-type="canonical-book-uuid" data-value="6a88da29-8d6a-4139-bafc-e179be9b241d"/>
        </div>
        <p>Content</p>
        </div>
        </body>
        </html>
    """
    book1_baked_meta_content = {
        "1ba7e813-2d8a-4b73-87a1-876cfb5e7b58@version": {
            "id": "1ba7e813-2d8a-4b73-87a1-876cfb5e7b58",
            "slug": "book1",
            "tree": {
                "id": "1ba7e813-2d8a-4b73-87a1-876cfb5e7b58@version",
                "slug": "book1",
                "contents": [
                    {
                        "id": "9f049b16-15e9-4725-8c8b-4908a3e2be5e@",
                        "slug": "book1-page1",
                    },
                    {
                        "id": "cffe96ff-cab6-453c-9996-ed6abe5d9b13e@",
                        "slug": "book1-page2",
                    },
                    {
                        "id": "cea7795c-c138-4356-a221-f5eed5ad1adc@",
                        "slug": "book1-page3",
                    },
                ],
            },
        }
    }
    book1_baked = baked_dir / "book1.baked.xhtml"
    book1_baked_meta = baked_meta_dir / "book1.baked-metadata.json"
    book1_baked.write_text(book1_baked_content)
    book1_baked_meta.write_text(json.dumps(book1_baked_meta_content))

    mocker.patch(
        "sys.argv",
        [
            "",
            str(baked_dir),
            str(baked_meta_dir),
            source_book_slug,
            str(linked_xhtml),
            str("testversion"),
            "--mock-otherbook",
        ],
    )
    link_single.main()

    expected_links = [
        [
            ("id", "l1"),
            ("href", "mock-inter-book-link"),
            ("data-book-uuid", "mock-inter-book-uuid"),
        ],
        [
            ("id", "l2"),
            ("href", "mock-inter-book-link"),
            ("data-book-uuid", "mock-inter-book-uuid"),
        ],
        [("id", "l3"), ("href", "/contents/9f049b16-15e9-4725-8c8b-4908a3e2be5e")],
        [
            ("id", "l4"),
            ("href", "mock-inter-book-link"),
            ("data-book-uuid", "mock-inter-book-uuid"),
        ],
    ]

    tree = etree.parse(str(linked_xhtml))

    parsed_links = tree.xpath(
        '//x:a[@href and starts-with(@href, "mock-inter-book-link") or starts-with(@href, "./") '
        'or starts-with(@href, "/contents")]',
        namespaces={"x": "http://www.w3.org/1999/xhtml"},
    )

    check_links = [link.items() for link in parsed_links]

    assert check_links == expected_links

    with pytest.raises(Exception, match=r"Could not find canonical book"):
        mocker.patch(
            "sys.argv",
            [
                "",
                str(baked_dir),
                str(baked_meta_dir),
                source_book_slug,
                str(linked_xhtml),
                str("testversion"),
            ],
        )
        link_single.main()


def test_ensure_isoformat():
    """Test ensure_isoformat utility function"""
    assert (
        utils.ensure_isoformat("2021-03-22T14:14:33.17588-05:00")
        == "2021-03-22T14:14:33.17588-05:00"
    )
    assert (
        utils.ensure_isoformat("2021-03-23T11:34:33.989606-05:00")
        == "2021-03-23T11:34:33.989606-05:00"
    )
    assert (
        utils.ensure_isoformat("2018/10/01 14:04:45 -0500")
        == "2018-10-01T14:04:45-05:00"
    )
    assert (
        utils.ensure_isoformat("2020/12/21 16:05:52.185 US/Central")
        == "2020-12-21T16:05:52.185000-06:00"
    )
    assert (
        utils.ensure_isoformat("2020/09/15 13:39:55.802 GMT-5")
        == "2020-09-15T13:39:55.802000-05:00"
    )
    assert (
        utils.ensure_isoformat("2018/09/25 06:57:44 GMT-5")
        == "2018-09-25T06:57:44-05:00"
    )
    with pytest.raises(
        Exception, match="Could not convert non ISO8601 timestamp: unexpectedtimeformat"
    ):
        utils.ensure_isoformat("unexpectedtimeformat")


# Profiler test


def test_convert_ms():
    assert profiler.convert_ms(2000) == "2 seconds"
    assert profiler.convert_ms(1000 * 60) == "1 minute(s)"
    assert profiler.convert_ms(1000 * 60 * 60) == "1 hour(s)"


# CNX EPUB Tests


class HTMLParsingTestCase(unittest.TestCase):
    maxDiff = None

    def test_metadata_parsing(self):
        """Verify the parsing of metadata from an HTML document."""
        html_doc_filepath = os.path.join(
            TEST_DATA_DIR,
            "cnx_test",
            "book",
            "content",
            "e78d4f90-e078-49d2-beac-e95e8be70667@3.xhtml",
        )

        with open(html_doc_filepath, "r") as fb:
            html = etree.parse(fb)
            metadata = html_parser.parse_metadata(html)

        expected_metadata = {
            'summary': None,
            'authors': [
                {'id': 'https://github.com/marknewlyn',
                 'name': 'Mark Horner',
                 'type': 'github-id'},
                {'id': 'https://cnx.org/member_profile/sarblyth',
                 'name': 'Sarah Blyth',
                 'type': 'cnx-id'},
                {'id': 'https://example.org/profiles/charrose',
                 'name': 'Charmaine St. Rose',
                 'type': 'openstax-id'}],
            'copyright_holders': [
                {'id': 'https://cnx.org/member_profile/ream',
                 'name': 'Ream',
                 'type': 'cnx-id'}],
            'created': '2013/03/19 15:01:16 -0500',
            'editors': [{'id': None, 'name': 'I. M. Picky', 'type': None}],
            'illustrators': [{'id': None, 'name': 'Francis Hablar',
                              'type': None}],
            'keywords': ['South Africa'],
            'license_text': 'CC-By 4.0',
            'license_url': 'http://creativecommons.org/licenses/by/4.0/',
            'publishers': [{'id': None, 'name': 'Ream', 'type': None}],
            'revised': '2013/06/18 15:22:55 -0500',
            'subjects': ['Science and Mathematics'],
            'title': 'Document One of Infinity',
            'translators': [{'id': None, 'name': 'Francis Hablar',
                             'type': None}],
            'cnx-archive-uri': 'e78d4f90-e078-49d2-beac-e95e8be70667@3',
            'cnx-archive-shortid': '541PkOB4@3',
            'derived_from_uri': 'http://example.org/contents/id@ver',
            'derived_from_title': 'Wild Grains and Warted Feet',
            'language': 'en',
            'version': '3',
            'canonical_book_uuid': 'ea4244ce-dd9c-4166-9c97-acae5faf0ba1',
            'slug': None,
            'noindex': False,
        }
        self.assertEqual(metadata, expected_metadata)


class BaseModelTestCase(unittest.TestCase):

    def make_binder(self, id=None, nodes=None, metadata=None):
        """Make a ``Binder`` instance.
        If ``id`` is not supplied, a ``TranslucentBinder`` is made.
        """
        if id is None:
            binder = cnx_models.TranslucentBinder(nodes, metadata)
        else:
            binder = cnx_models.Binder(id, nodes, metadata)
        return binder

    def make_document(self, id, content=b"", metadata={}):
        return cnx_models.Document(id, io.BytesIO(content), metadata=metadata)

    def make_document_pointer(self, ident_hash, metadata={}):
        return cnx_models.DocumentPointer(ident_hash, metadata=metadata)

    def make_resource(self, *args, **kwargs):
        return cnx_models.Resource(*args, **kwargs)


class ModelAttributesTestCase(BaseModelTestCase):

    def test_binder_attribs(self):
        binder = self.make_binder("8d75ea29@3")

        self.assertEqual(binder.id, "8d75ea29")
        self.assertEqual(binder.ident_hash, "8d75ea29@3")
        self.assertEqual(binder.metadata["version"], "3")

        binder.ident_hash = "67e4ag@4.5"
        self.assertEqual(binder.id, "67e4ag")
        self.assertEqual(binder.ident_hash, "67e4ag@4.5")
        self.assertEqual(binder.metadata["version"], "4.5")

        with self.assertRaises(ValueError) as caughtexception:
            binder.ident_hash = "67e4ag"
            self.assertContains(caughtexception, "requires version")

        del binder.id
        with self.assertRaises(AttributeError) as caughtexception:
            _ = binder.id
            self.assertContains(caughtexception, "object has no attribute")

        binder.id = "456@2"
        self.assertEqual(binder.id, "456")
        self.assertEqual(binder.ident_hash, "456@2")
        self.assertEqual(binder.metadata["version"], "2")

    def test_document_attribs(self):
        document = self.make_document("8d75ea29@3")

        self.assertEqual(document.id, "8d75ea29")
        self.assertEqual(document.ident_hash, "8d75ea29@3")
        self.assertEqual(document.metadata["version"], "3")

        document.ident_hash = "67e4ag@4.5"
        self.assertEqual(document.id, "67e4ag")
        self.assertEqual(document.ident_hash, "67e4ag@4.5")
        self.assertEqual(document.metadata["version"], "4.5")

        with self.assertRaises(ValueError) as caughtexception:
            document.ident_hash = "67e4ag"
            self.assertContains(caughtexception, "requires version")

        del document.id
        with self.assertRaises(AttributeError) as caughtexception:
            _ = document.id
            self.assertContains(caughtexception, "object has no attribute")

        document.id = "456@2"
        self.assertEqual(document.id, "456")
        self.assertEqual(document.ident_hash, "456@2")
        self.assertEqual(document.metadata["version"], "2")


class TreeUtilityTestCase(BaseModelTestCase):

    def test_binder_to_tree(self):
        binder = self.make_binder(
            "8d75ea29",
            metadata={"version": "3", "title": "Book One"},
            nodes=[
                self.make_binder(
                    None,
                    metadata={"title": "Part One"},
                    nodes=[
                        self.make_binder(
                            None,
                            metadata={"title": "Chapter One"},
                            nodes=[
                                self.make_document(
                                    id="e78d4f90",
                                    metadata={"version": "3", "title": "Document One"},
                                )
                            ],
                        ),
                        self.make_binder(
                            None,
                            metadata={"title": "Chapter Two"},
                            nodes=[
                                self.make_document(
                                    id="3c448dc6",
                                    metadata={"version": "1", "title": "Document Two"},
                                )
                            ],
                        ),
                    ],
                ),
                self.make_binder(
                    None,
                    metadata={"title": "Part Two"},
                    nodes=[
                        self.make_binder(
                            None,
                            metadata={"title": "Chapter Three"},
                            nodes=[
                                self.make_document(
                                    id="ad17c39c",
                                    metadata={
                                        "version": "2",
                                        "title": "Document Three",
                                    },
                                )
                            ],
                        )
                    ],
                ),
                self.make_binder(
                    "4e5390a5@2",
                    metadata={"title": "Part Three"},
                    nodes=[
                        self.make_binder(
                            None,
                            metadata={"title": "Chapter Four"},
                            nodes=[
                                self.make_document(
                                    id="7c52af05",
                                    metadata={"version": "1", "title": "Document Four"},
                                )
                            ],
                        )
                    ],
                ),
            ],
        )

        expected_tree = {
            "id": "8d75ea29@3",
            "shortId": None,
            "contents": [
                {
                    "id": "subcol",
                    "shortId": None,
                    "contents": [
                        {
                            "id": "subcol",
                            "shortId": None,
                            "contents": [
                                {
                                    "id": "e78d4f90@3",
                                    "shortId": None,
                                    "title": "Document One",
                                }
                            ],
                            "title": "Chapter One",
                        },
                        {
                            "id": "subcol",
                            "shortId": None,
                            "contents": [
                                {
                                    "id": "3c448dc6@1",
                                    "shortId": None,
                                    "title": "Document Two",
                                }
                            ],
                            "title": "Chapter Two",
                        },
                    ],
                    "title": "Part One",
                },
                {
                    "id": "subcol",
                    "shortId": None,
                    "contents": [
                        {
                            "id": "subcol",
                            "shortId": None,
                            "contents": [
                                {
                                    "id": "ad17c39c@2",
                                    "shortId": None,
                                    "title": "Document Three",
                                }
                            ],
                            "title": "Chapter Three",
                        }
                    ],
                    "title": "Part Two",
                },
                {
                    "id": "4e5390a5@2",
                    "shortId": None,
                    "contents": [
                        {
                            "id": "subcol",
                            "shortId": None,
                            "contents": [
                                {
                                    "id": "7c52af05@1",
                                    "shortId": None,
                                    "title": "Document Four",
                                }
                            ],
                            "title": "Chapter Four",
                        }
                    ],
                    "title": "Part Three",
                },
            ],
            "title": "Book One",
        }

        tree = cnx_models.model_to_tree(binder)
        self.assertEqual(tree, expected_tree)

    def test_flatten_model(self):
        binder = self.make_binder(
            "8d75ea29",
            metadata={"version": "3", "title": "Book One"},
            nodes=[
                self.make_binder(
                    None,
                    metadata={"title": "Part One"},
                    nodes=[
                        self.make_binder(
                            None,
                            metadata={"title": "Chapter One"},
                            nodes=[
                                self.make_document(
                                    id="e78d4f90",
                                    metadata={"version": "3", "title": "Document One"},
                                )
                            ],
                        ),
                        self.make_binder(
                            None,
                            metadata={"title": "Chapter Two"},
                            nodes=[
                                self.make_document(
                                    id="3c448dc6",
                                    metadata={"version": "1", "title": "Document Two"},
                                )
                            ],
                        ),
                    ],
                ),
                self.make_binder(
                    None,
                    metadata={"title": "Part Two"},
                    nodes=[
                        self.make_binder(
                            None,
                            metadata={"title": "Chapter Three"},
                            nodes=[
                                self.make_document(
                                    id="ad17c39c",
                                    metadata={
                                        "version": "2",
                                        "title": "Document Three",
                                    },
                                )
                            ],
                        )
                    ],
                ),
            ],
        )
        expected_titles = [
            "Book One",
            "Part One",
            "Chapter One",
            "Document One",
            "Chapter Two",
            "Document Two",
            "Part Two",
            "Chapter Three",
            "Document Three",
        ]

        titles = [m.metadata["title"] for m in cnx_models.flatten_model(binder)]
        self.assertEqual(titles, expected_titles)

    def test_flatten_to_documents(self):
        binder = self.make_binder(
            "8d75ea29",
            metadata={"version": "3", "title": "Book One"},
            nodes=[
                self.make_binder(
                    None,
                    metadata={"title": "Part One"},
                    nodes=[
                        self.make_binder(
                            None,
                            metadata={"title": "Chapter One"},
                            nodes=[
                                self.make_document(
                                    id="e78d4f90",
                                    metadata={"version": "3", "title": "Document One"},
                                )
                            ],
                        ),
                        self.make_document_pointer(
                            ident_hash="844a99e5@1", metadata={"title": "Pointing"}
                        ),
                        self.make_binder(
                            None,
                            metadata={"title": "Chapter Two"},
                            nodes=[
                                self.make_document(
                                    id="3c448dc6",
                                    metadata={"version": "1", "title": "Document Two"},
                                )
                            ],
                        ),
                    ],
                ),
                self.make_binder(
                    None,
                    metadata={"title": "Part Two"},
                    nodes=[
                        self.make_binder(
                            None,
                            metadata={"title": "Chapter Three"},
                            nodes=[
                                self.make_document(
                                    id="ad17c39c",
                                    metadata={
                                        "version": "2",
                                        "title": "Document Three",
                                    },
                                )
                            ],
                        )
                    ],
                ),
            ],
        )

        # Test for default, Document only results.
        expected_titles = ["Document One", "Document Two", "Document Three"]
        titles = [d.metadata["title"] for d in cnx_models.flatten_to_documents(binder)]
        self.assertEqual(titles, expected_titles)

        # Test for included DocumentPointer results.
        expected_titles = ["Document One", "Pointing", "Document Two", "Document Three"]
        titles = [
            d.metadata["title"]
            for d in cnx_models.flatten_to_documents(binder, include_pointers=True)
        ]
        self.assertEqual(titles, expected_titles)


class ModelBehaviorTestCase(unittest.TestCase):

    def test_document_w_references(self):
        """Documents are loaded then parsed to show their
        references within the HTML content.
        """
        expected_uris = [
            "http://example.com/people/old-mcdonald",
            "http://cnx.org/contents/5f3acd92@3",
            "../resources/nyan-cat.gif",
        ]
        content = """\
<body>
<h1> McDonald Bio </h1>
<p>There is a farmer named <a href="{}">Old McDonald</a>. Plants grow on his farm and animals live there. He himself is vegan, and so he wrote a book about <a href="{}">Vegan Farming</a>.</p>
<img src="{}"/>
<span>Ei ei O.</span>
</body>
""".format(
            *expected_uris
        )

        document = cnx_models.Document("mcdonald", content)

        self.assertEqual(len(document.references), 3)
        are_external = [r.remote_type == "external" for r in document.references]
        self.assertEqual([True, True, False], are_external)
        self.assertEqual(expected_uris, [r.uri for r in document.references])

        # reload the content
        document.content = content
        # update some references
        document.references[0].uri = "https://example.com/people/old-mcdonald"
        self.assertTrue(
            b'<a href="https://example.com/people/old-mcdonald">' in document.content
        )

    def test_document_w_bound_references(self):
        starting_uris = [
            "../resources/openstax.png",
            "m23409.xhtml",
        ]
        content = """\
<body>
<h1>Reference replacement test-case</h1>
<p>Link to <a href="{}">a local legacy module</a>.</p>
<img src="{}"/>
<p>Fin.</p>
</body>
""".format(
            *starting_uris
        )

        document = cnx_models.Document("document", content)

        self.assertEqual(len(document.references), 2)
        are_external = [r.remote_type == "external" for r in document.references]
        self.assertEqual([False, False], are_external)
        self.assertEqual(starting_uris, [r.uri for r in document.references])

        # Now bind the model to the reference.
        resource_uri_tmplt = "/resources/{}"
        resource_name = "36ad78c3"
        resource = mock.Mock()
        resource.id = resource_name
        document.references[0].bind(resource, "/resources/{}")

        expected_uris = [
            resource_uri_tmplt.format(resource_name),
            starting_uris[1],
        ]
        self.assertEqual(expected_uris, [r.uri for r in document.references])

        # And change it the resource identifier
        changed_resource_name = "smoo.png"
        resource.id = changed_resource_name
        expected_uris = [
            resource_uri_tmplt.format(changed_resource_name),
            starting_uris[1],
        ]
        self.assertEqual(expected_uris, [r.uri for r in document.references])

    def test_document_content(self):
        with open(
            os.path.join(
                TEST_DATA_DIR, "cnx_test", "fb74dc89-47d4-4e46-aac1-b8682f487bd5@1.json"
            ),
            "r",
        ) as f:
            metadata = json.loads(f.read())
        document = cnx_models.Document('document', metadata['content'])
        self.assertTrue(b'To demonstrate the potential of online publishing'
                        in document.content)


def test_ppt_parsing(mocker):
    pptify_book.configure_i18n("en")

    def text_content(elem):
        return "".join(elem.itertext(None)).strip()

    input_baked_xhtml = os.path.join(TEST_DATA_DIR, "collection.mathified.xhtml")
    tree = etree.parse(str(input_baked_xhtml), None)
    book = pptify_book.Book(tree.getroot())
    chapters = book.get_chapters()
    assert str(book.get_doc_dir()) == os.path.dirname(input_baked_xhtml)
    assert book.get_title() == "University Physics Volume 2"
    assert [(ch.get_title(), ch.get_number()) for ch in chapters] == [
        ("Temperature and Heat", "1"),
        ("The Kinetic Theory of Gases", "2"),
        ("The First Law of Thermodynamics", "3"),
        ("The Second Law of Thermodynamics", "4"),
        ("Electric Charges and Fields", "5"),
        ("Gauss's Law", "6"),
        ("Electric Potential", "7"),
        ("Capacitance", "8"),
        ("Current and Resistance", "9"),
        ("Direct-Current Circuits", "10"),
        ("Magnetic Forces and Fields", "11"),
        ("Sources of Magnetic Fields", "12"),
        ("Electromagnetic Induction", "13"),
        ("Inductance", "14"),
        ("Alternating-Current Circuits", "15"),
        ("Electromagnetic Waves", "16"),
    ]
    assert [ch.get_chapter_outline() for ch in chapters] == [
        [
            "Temperature and Thermal Equilibrium",
            "Thermometers and Temperature Scales",
            "Thermal Expansion",
            "Heat Transfer, Specific Heat, and Calorimetry",
            "Phase Changes",
            "Mechanisms of Heat Transfer",
        ],
        [
            "Molecular Model of an Ideal Gas",
            "Pressure, Temperature, and RMS Speed",
            "Heat Capacity and Equipartition of Energy",
            "Distribution of Molecular Speeds",
        ],
        [
            "Thermodynamic Systems",
            "Work, Heat, and Internal Energy",
            "First Law of Thermodynamics",
            "Thermodynamic Processes",
            "Heat Capacities of an Ideal Gas",
            "Adiabatic Processes for an Ideal Gas",
        ],
        [
            "Reversible and Irreversible Processes",
            "Heat Engines",
            "Refrigerators and Heat Pumps",
            "Statements of the Second Law of Thermodynamics",
            "The Carnot Cycle",
            "Entropy",
            "Entropy on a Microscopic Scale",
        ],
        [
            "Electric Charge",
            "Conductors, Insulators, and Charging by Induction",
            "Coulomb's Law",
            "Electric Field",
            "Calculating Electric Fields of Charge Distributions",
            "Electric Field Lines",
            "Electric Dipoles",
        ],
        [
            "Electric Flux",
            "Explaining Gauss’s Law",
            "Applying Gauss’s Law",
            "Conductors in Electrostatic Equilibrium",
        ],
        [
            "Electric Potential Energy",
            "Electric Potential and Potential Difference",
            "Calculations of Electric Potential",
            "Determining Field from Potential",
            "Equipotential Surfaces and Conductors",
            "Applications of Electrostatics",
        ],
        [
            "Capacitors and Capacitance",
            "Capacitors in Series and in Parallel",
            "Energy Stored in a Capacitor",
            "Capacitor with a Dielectric",
            "Molecular Model of a Dielectric",
        ],
        [
            "Electrical Current",
            "Model of Conduction in Metals",
            "Resistivity and Resistance",
            "Ohm's Law",
            "Electrical Energy and Power",
            "Superconductors",
        ],
        [
            "Electromotive Force",
            "Resistors in Series and Parallel",
            "Kirchhoff's Rules",
            "Electrical Measuring Instruments",
            "RC Circuits",
            "Household Wiring and Electrical Safety",
        ],
        [
            "Magnetism and Its Historical Discoveries",
            "Magnetic Fields and Lines",
            "Motion of a Charged Particle in a Magnetic Field",
            "Magnetic Force on a Current-Carrying Conductor",
            "Force and Torque on a Current Loop",
            "The Hall Effect",
            "Applications of Magnetic Forces and Fields",
        ],
        [
            "The Biot-Savart Law",
            "Magnetic Field Due to a Thin Straight Wire",
            "Magnetic Force between Two Parallel Currents",
            "Magnetic Field of a Current Loop",
            "Ampère’s Law",
            "Solenoids and Toroids",
            "Magnetism in Matter",
        ],
        [
            "Faraday’s Law",
            "Lenz's Law",
            "Motional Emf",
            "Induced Electric Fields",
            "Eddy Currents",
            "Electric Generators and Back Emf",
            "Applications of Electromagnetic Induction",
        ],
        [
            "Mutual Inductance",
            "Self-Inductance and Inductors",
            "Energy in a Magnetic Field",
            "RL Circuits",
            "Oscillations in an LC Circuit",
            "RLC Series Circuits",
        ],
        [
            "AC Sources",
            "Simple AC Circuits",
            "RLC Series Circuits with AC",
            "Power in an AC Circuit",
            "Resonance in an AC Circuit",
            "Transformers",
        ],
        [
            "Maxwell’s Equations and Electromagnetic Waves",
            "Plane Electromagnetic Waves",
            "Energy Carried by Electromagnetic Waves",
            "Momentum and Radiation Pressure",
            "The Electromagnetic Spectrum",
        ],
    ]
    all_pages = list(chain(*[ch.get_pages() for ch in chapters]))
    all_figures = list(chain(*[p.get_figures() for p in all_pages]))
    all_tables = list(chain(*[p.get_tables() for p in all_pages]))
    assert len(all_pages) == 111
    assert len(all_figures) == 447
    assert len(all_tables) == 40
    assert [text_content(table.get_title()) for table in all_tables if table.has_number()] == [
        'Table 1.1 Temperature Conversions',
        'Table 1.2 Thermal Expansion Coefficients',
        'Table 1.3 Specific Heats of Various Substances[1]',
        'Table 1.4 Heats of Fusion and Vaporization[1]',
        'Table 1.5 Thermal Conductivities of Common Substances',
        'Table 2.1 Critical Temperatures and Pressures for Various Substances',
        'Table 2.2 Vapor Pressure of Water at Various Temperatures',
        'Table 2.3 CV/RCV/R for Various Monatomic, Diatomic, and Triatomic Gases',
        'Table 3.1',
        'Table 3.2',
        'Table 3.3',
        'Table 4.1 Summary of Simple Thermodynamic Processes',
        'Table 8.1 Representative Values of Dielectric Constants and Dielectric Strengths of Various Materials at Room Temperature',
        'Table 9.1 Resistivities and Conductivities of Various Materials at 20 °C',
        'Table 9.2 Light Output of LED, Incandescent, and CFL Light Bulbs',
        'Table 9.3 Superconductor Critical Temperatures',
        'Table 10.1 Summary for Equivalent Resistance and Capacitance in Series and Parallel Combinations',
        'Table 12.1 Magnetic Moments of Some Atoms',
        'Table 12.2 Magnetic Susceptibilities',
        'Table 16.1 Electromagnetic Waves',
    ]
    assert all(fig.get_src() is not None for fig in all_figures)
    numbered_figures = (fig for fig in all_figures if fig.has_number())
    for fig in numbered_figures:
        assert isinstance(fig.get_number(), str) and fig.get_number().strip() != ""
        assert isinstance(fig.get_caption(), str)
        assert isinstance(fig.get_src(), str)
        assert isinstance(fig.get_alt(), str)
    assert [p for p in all_pages if p.is_summary] == []
    for p in all_pages:
        if p.is_introduction:
            assert p.get_title().lower() == "introduction"
            assert p.is_summary is False
            assert isinstance(p.get_learning_objectives(), list)
        elif p.is_summary:
            assert p.is_introduction is False
        else:
            assert isinstance(p.get_title(), str)
            assert isinstance(p.get_number(), str)
    test_pages = all_pages[:10]
    shuffled_pages = test_pages[::-1]
    assert shuffled_pages != test_pages
    sorted_pages = list(pptify_book.sort_by_document_index(shuffled_pages))
    assert sorted_pages == test_pages

    # First scenario: Section without learning-objectives class
    # In this case, we guess based on title text
    test_page_xhtml = etree.fromstring(
        """
        <html xmlns="http://www.w3.org/1999/xhtml">
            <div data-type="page">
                <section>
                    <h2 data-type="title">Learning Objectives</h2>
                    <p>By the end of this section you should be able to</p>
                    <ul>
                        <li>a</li>
                        <li>b</li>
                    </ul>
                </section>
            </div>
        </html>
        """,
        None
    )
    page_elem = test_page_xhtml.xpath('descendant::*[@data-type = "page"]')[0]
    test_page = pptify_book.Page(mocker.stub(), '1', page_elem)
    assert list(map(text_content, test_page.get_learning_objectives())) == ['a', 'b']

    # Second scenario: Ideal case of LO with learning-objectices class
    test_page_xhtml = etree.fromstring(
        """
        <html xmlns="http://www.w3.org/1999/xhtml">
            <div data-type="page">
                <section class="learning-objectives">
                    <h2 data-type="title">Learning Objectives</h2>
                    <p>By the end of this section you should be able to</p>
                    <ul>
                        <li>a</li>
                        <li>b</li>
                    </ul>
                </section>
            </div>
        </html>
        """,
        None
    )
    page_elem = test_page_xhtml.xpath('descendant::*[@data-type = "page"]')[0]
    test_page = pptify_book.Page(mocker.stub(), '1', page_elem)
    assert list(map(text_content, test_page.get_learning_objectives())) == ['a', 'b']

    # Third scenario: abstract
    test_page_xhtml = etree.fromstring(
        """
        <html xmlns="http://www.w3.org/1999/xhtml">
            <div data-type="page">
                <div data-type="abstract">
                    <h3 data-type="title">Learning Objectives</h3>
                    <ul>
                        <li>
                            <span class="os-abstract-token">1.1.1</span>
                            <span class="os-abstract-content">a</span>
                        </li>
                        <li>
                            <span class="os-abstract-token">1.1.2</span>
                            <span class="os-abstract-content">b</span>
                        </li>
                    </ul>
                </div>
            </div>
        </html>
        """,
        None
    )
    page_elem = test_page_xhtml.xpath('descendant::*[@data-type = "page"]')[0]
    test_page = pptify_book.Page(mocker.stub(), '1', page_elem)
    assert list(map(text_content, test_page.get_learning_objectives())) == ['a', 'b']


@pytest.mark.parametrize('lang', ['en', 'es', 'pl'])
def test_ppt_slide_content(mocker, lang):
    namespace = "http://www.w3.org/1999/xhtml"
    E = ElementMaker(namespace=namespace, nsmap={None: namespace})
    
    def figure_maker(
        *,
        src="",
        alt="test-figure-alt",
        caption="test-figure-caption",
        number="1",
        has_caption=True,
    ):
        figure = pptify_book.Figure(mocker.stub())
        figure.get_src = lambda: src
        figure.get_alt = lambda: alt
        figure.get_caption = lambda: caption
        figure.get_number = lambda: number
        figure.has_caption = lambda: has_caption
        return figure
    
    def table_maker(
        *,
        number="1",
        has_caption=True,
        html=E.div(E.table(E.tr(E.td("test")))),
        caption="caption",
        doc_dir="/doc_dir",
        real_alt_text=False,
    ):
        table = pptify_book.Table(html)
        table.has_number = lambda: number is not None
        table.get_number = lambda: number
        table.get_title = lambda: f"Table {number}"
        table.get_caption = lambda: caption
        table.has_caption = lambda: has_caption
        table.get_doc_dir = lambda: doc_dir
        if not real_alt_text:
            table.get_alt_text = lambda _: caption
        return table

    def page_maker(
        *,
        parent_chapter,
        title="test-page",
        number="1",
        learning_objectives=None,
        is_introduction=False,
        figures=None,
        tables=None,
    ):
        page = pptify_book.Page(parent_chapter, number, mocker.stub())
        class_list = []
        if is_introduction:
            class_list.append("introduction")
        page.get_title = lambda: title
        page.get_learning_objectives = lambda: learning_objectives or []
        page.get_figures = lambda: figures or []
        page.get_tables = lambda: tables or []
        page.element.get = lambda k, d=None: (
            " ".join(class_list) if k == "class" else d
        )
        return page

    def chapter_maker(*, title="test-chapter", number="1", pages=[]):
        chapter = pptify_book.Chapter(number, mocker.stub())
        chapter.get_title = lambda: title
        chapter.get_pages = lambda: pages
        return chapter
    
    mocker.patch("bakery_scripts.pptify_book.sort_by_document_index", lambda elems: elems)
    pptify_book.configure_i18n(lang)

    pages = []
    chapter_min = chapter_maker(pages=pages)
    pages.append(page_maker(parent_chapter=chapter_min))

    slide_contents = list(pptify_book.chapter_to_slide_contents(chapter_min))
    assert len(slide_contents) == 1
    assert isinstance(slide_contents[0], pptify_book.OutlineSlideContent)
    assert slide_contents[0].bullets == ['test-page']

    pages = []
    chapter_no_figures = chapter_maker(pages=pages)
    pages.append(page_maker(parent_chapter=chapter_no_figures, learning_objectives=["one", "two", "three"]))
    slide_contents = list(pptify_book.chapter_to_slide_contents(chapter_no_figures))
    assert len(slide_contents) == 2
    assert isinstance(slide_contents[0], pptify_book.OutlineSlideContent)
    assert isinstance(slide_contents[1], pptify_book.OutlineSlideContent)
    assert slide_contents[1].bullets == ['one', 'two', 'three']

    pages = []
    chapter_with_figures = chapter_maker(pages=pages)
    pages.append(page_maker(parent_chapter=chapter_with_figures, figures=[figure_maker(src="a.png")]))
    slide_contents = list(pptify_book.chapter_to_slide_contents(chapter_with_figures))
    assert len(slide_contents) == 2
    assert isinstance(slide_contents[0], pptify_book.OutlineSlideContent)
    assert isinstance(slide_contents[1], pptify_book.FigureSlideContent)
    assert slide_contents[1].src == 'a.png'
    assert slide_contents[1].alt == 'test-figure-alt'

    table_elem = E.table()
    table = table_maker(html=E.div(table_elem))
    pages = []
    chapter = chapter_maker(pages=pages)
    pages.append(
        page_maker(
            parent_chapter=chapter,
            learning_objectives=["one", "two", "three"],
            figures=[
                figure_maker(has_caption=False),  # unnumbered figures should be ignored
                figure_maker(src="a.png"),
            ],
            tables=[table]
        )
    )
    slide_contents = list(pptify_book.chapter_to_slide_contents(chapter))
    assert len(slide_contents) == 4
    assert isinstance(slide_contents[0], pptify_book.OutlineSlideContent)
    assert isinstance(slide_contents[1], pptify_book.OutlineSlideContent)
    assert isinstance(slide_contents[2], pptify_book.FigureSlideContent)
    assert isinstance(slide_contents[3], pptify_book.TableSlideContent)
    assert slide_contents[2].src == 'a.png'
    assert slide_contents[3].os_table is table

    # Test splitting large slides
    large_slide = pptify_book.OutlineSlideContent(
        title="Large slide",
        numbered=True,
        bullets=[str(n) for n in range(19)]
    )

    small_slide = pptify_book.OutlineSlideContent(
        title="Small slide",
        numbered=False,
        heading="Small",
        bullets=[str(n) for n in range(5)]
    )

    slides = pptify_book.split_large_bullet_lists([large_slide, small_slide])

    assert list(slides) == [
        pptify_book.OutlineSlideContent(
            title='Large slide (1 of 3)',
            bullets=['0', '1', '2', '3', '4', '5', '6', '7', '8'],
            heading=None,
            numbered=True,
            number_offset=1,
            notes=None
        ),
        pptify_book.OutlineSlideContent(
            title='Large slide (2 of 3)',
            bullets=['9', '10', '11', '12', '13', '14', '15', '16', '17'],
            numbered=True,
            number_offset=10,
        ),
        pptify_book.OutlineSlideContent(
            title='Large slide (3 of 3)',
            bullets=['18'],
            numbered=True,
            number_offset=19,
        ),
        pptify_book.OutlineSlideContent(
            title='Small slide',
            notes=None,
            bullets=[
                '0', '1', '2', '3', '4'
            ],
            heading='Small',
            numbered=False,
            number_offset=1,
        )
    ]

    # Test that split slides does not touch other slide types
    slide_contents = [
        pptify_book.FigureSlideContent(
            src="a.png", title="test", alt="ing", caption="123"
        )
    ]
    slides = pptify_book.split_large_bullet_lists(slide_contents)
    assert list(slides) == [
        pptify_book.FigureSlideContent(
            src="a.png", title="test", alt="ing", caption="123"
        )
    ]

    # SlideContent converted to html correctly
    slides = [
        pptify_book.OutlineSlideContent(
            title='Chapter outline',
            notes=None,
            bullets=['test-page'],
            heading=None,
            numbered=True,
            number_offset=1,
        ),
        pptify_book.OutlineSlideContent(
            title='1.1 test-page',
            notes=None,
            bullets=['one', 'two', 'three'],
            heading='Learning Objectives',
            numbered=False,
            number_offset=1,
        ),
        pptify_book.FigureSlideContent(
            src="a.png",
            title="test",
            alt="ing",
            caption="123",
            notes="Figure slide",
        ),
        pptify_book.HTMLTableSlideContent(
            title='Table 1',
            notes=None,
            html=table_elem,
        )
    ]
    slides_etree = pptify_book.slide_contents_to_html(
        "title",
        "subtitle",
        slides
    )
    expected = """<html xmlns="http://www.w3.org/1999/xhtml"><head><title>title</title><meta name="subtitle" content="subtitle"/></head><body><h2>Chapter outline</h2><ol start="1"><li>test-page</li></ol><h2>1.1 test-page</h2><strong>Learning Objectives</strong><ul><li>one</li><li>two</li><li>three</li></ul><h2>test</h2><figure><img src="a.png" alt="123" title="ing"/></figure><div class="notes"><div>Figure slide</div></div><h2>Table 1</h2><table/></body></html>"""
    assert etree.tostring(slides_etree, encoding="unicode") == expected

    # Test table transformation
    os_table_to_image_stub = mocker.patch("bakery_scripts.pptify_book.os_table_to_image")
    image_save_stub = mocker.patch("bakery_scripts.pptify_book.Image.Image.save")
    uuid4_stub = mocker.patch("bakery_scripts.pptify_book.uuid4")
    uuid4_stub.return_value = "00000000-0000-0000-0000-000000000000"
    os_table_to_image_stub.return_value = Image.new("RGBA", (100, 100))
    os_table_to_image_stub.start()
    image_save_stub.start()
    uuid4_stub.start()
    # Tables with nested HTML are an absolute disqualifier — must fall back to image
    slides_nested = [
        pptify_book.TableSlideContent(
            title="Test",
            os_table=table_maker(html=E.div(E.table(E.tr(E.td(E.table(E.tr(E.td("nested")))))))),
        ),
        pptify_book.TableSlideContent(
            title="Test 2",
            os_table=table_maker(html=E.div(E.table(E.tr(E.td(E.table(E.tr(E.td("nested")))))))),
        ),
        pptify_book.OutlineSlideContent(
            title='Chapter outline',
            notes=None,
            bullets=['test-page'],
            heading=None,
            numbered=True,
            number_offset=1,
        ),
    ]
    results = pptify_book.handle_tables(slides_nested, Path("/resources"), [])
    results = list(results)[:-1]
    assert image_save_stub.mock_calls[1].args == (Path("/resources/00000000-0000-0000-0000-000000000000.png"),)
    assert image_save_stub.mock_calls[2].args == (Path("/resources/00000000-0000-0000-0000-000000000000.png"),)
    assert len(results) == 2
    assert all(isinstance(s, pptify_book.FigureSlideContent) for s in results)

    image_save_stub.reset_mock()
    # Simple small tables fit via _estimate_height — use HTML (no image fallback)
    slides_simple = [
        pptify_book.TableSlideContent(
            title="Test",
            os_table=table_maker(),
        ),
        pptify_book.TableSlideContent(
            title="Test 2",
            os_table=table_maker(),
        ),
        pptify_book.OutlineSlideContent(
            title='Chapter outline',
            notes=None,
            bullets=['test-page'],
            heading=None,
            numbered=True,
            number_offset=1,
        ),
    ]
    results = pptify_book.handle_tables(slides_simple, Path("/resources"), [])
    results = list(results)[:-1]
    assert len(results) == 2
    image_save_stub.assert_not_called()
    assert all(isinstance(s, pptify_book.HTMLTableSlideContent) for s in results)

    # Test table alt text: aria-label attribute takes priority
    attributes = {"aria-label": "aria", "data-summary": "Summary text"}
    table_with_summary = table_maker(
        html=E.div(E.table(E.tr(E.td("data")), **attributes)),
        caption="This is a descriptive caption",
        real_alt_text=True,
    )
    alt_text = table_with_summary.get_alt_text("Table 1")
    assert alt_text == "aria"

    # Test table alt text: summary is used when no aria-label
    attributes = {"data-summary": "Summary text"}
    table_with_caption = table_maker(
        html=E.div(E.table(E.tr(E.td("data")), **attributes)),
        caption="This is a descriptive caption",
        real_alt_text=True,
    )
    alt_text = table_with_caption.get_alt_text("Table 1")
    assert alt_text == "Summary text"

    # Test table alt text generation without caption (empty caption)
    table_no_caption = table_maker(
        html=E.div(
            E.table(
                E.thead(E.tr(E.th("Column A"), E.th("Column B"))),
                E.tbody(
                    E.tr(E.td("Value 1"), E.td("Value 2")),
                    E.tr(E.td("Value 3"), E.td("Value 4"))
                ),
            )
        ),
        caption="",
        real_alt_text=True,
    )
    i18n = pptify_book.I18N_STRINGS.get(lang, pptify_book.I18N_STRINGS["en"])
    alt_text = table_no_caption.get_alt_text("Table 2")
    assert "Table 2" in alt_text
    assert i18n["columns"].format(columns="Column A, Column B") in alt_text
    assert i18n["row"].format(i=1, data="Value 1, Value 2") in alt_text
    assert i18n["row"].format(i=2, data="Value 3, Value 4") in alt_text

    table_no_caption = table_maker(
        html=E.div(
            E.table(
                E.thead(E.tr(E.th("Column A"), E.th("Column B")), E.tr(E.th("Column C"), E.th("Column D"))),
                E.tbody(
                    E.tr(E.td("Value 1"), E.td("Value 2")),
                    E.tr(E.td("Value 3"), E.td("Value 4"))
                ),
            )
        ),
        caption="",
        real_alt_text=True,
    )
    alt_text = table_no_caption.get_alt_text("Table 2")
    assert "Table 2" in alt_text
    assert i18n["table_heading_row"].format(i=1, columns="Column A, Column B") in alt_text
    assert i18n["row"].format(i=1, data="Value 1, Value 2") in alt_text
    assert i18n["row"].format(i=2, data="Value 3, Value 4") in alt_text

    # Test table alt text truncation for long text
    # Create table with many rows to generate long alt text
    rows = [E.tr(E.td(f"Very long data value {i}"), E.td(f"Another long value {i}")) for i in range(20)]
    table_long = table_maker(
        html=E.div(
            E.table(
                E.thead(E.tr(E.th("First Column Header"), E.th("Second Column Header"))),
                E.tbody(*rows)
            )
        ),
        caption="",
        real_alt_text=True,
    )
    alt_text_long = table_long.get_alt_text("Long Table")
    # Alt text should be quite long
    assert len(alt_text_long) > 200

    # Test that tall tables with many rows get row-split across multiple slides
    os_table_to_image_stub.return_value = Image.new("RGBA", (100, 1000))
    slides_with_alt = [
        pptify_book.TableSlideContent(
            title="Long Table",
            os_table=table_long,
        ),
    ]
    results = list(pptify_book.handle_tables(slides_with_alt, Path("/resources"), []))
    assert len(results) == 3
    assert all(isinstance(r, pptify_book.HTMLTableSlideContent) for r in results)
    assert results[0].title == "Long Table (1 of 3)"
    assert results[2].title == "Long Table (3 of 3)"

    # Test last-resort image fallback: table with complex rowspan that doesn't fit at any font size.
    # Hits the "nothing worked" branch at the bottom of handle_tables.
    table_with_rowspan = table_maker(
        html=E.div(E.table(
            E.tbody(
                E.tr(E.td("cell", rowspan="2"), E.td("other")),
                E.tr(E.td("second")),
            )
        )),
        caption="",
        real_alt_text=False,
    )
    find_font_pt_stub = mocker.patch("bakery_scripts.pptify_book._find_font_pt", return_value=None)
    slides_with_rowspan = [pptify_book.TableSlideContent(title="Rowspan Table", os_table=table_with_rowspan)]
    results = list(pptify_book.handle_tables(slides_with_rowspan, Path("/resources"), []))
    assert len(results) == 1
    assert isinstance(results[0], pptify_book.FigureSlideContent)
    # _find_font_pt stays patched for the rest of this function; subsequent handle_tables
    # calls all use nested tables which short-circuit before reaching _find_font_pt.

    # Test that handle_tables truncates alt text for tables that fall back to image.
    long_summary = "Long description: " + ("x " * 100)  # > 200 chars
    # Nested table to force image fallback (absolute disqualifier), with long data-summary
    table_single_row_long_alt = table_maker(
        html=E.div(E.table(E.tr(E.td(E.table(E.tr(E.td("data"))))), **{"data-summary": long_summary})),
        caption="",
        real_alt_text=True,
    )
    slides_with_long_alt = [
        pptify_book.TableSlideContent(title="Alt Table", os_table=table_single_row_long_alt),
    ]
    results = list(pptify_book.handle_tables(slides_with_long_alt, Path("/resources"), []))
    assert len(results) == 1
    result_slide = results[0]
    assert isinstance(result_slide, pptify_book.FigureSlideContent)
    # Alt should be truncated to 200 chars with ellipsis
    assert len(result_slide.alt) == 200
    assert result_slide.alt.endswith(i18n["full_description_in_notes"])
    # Notes should contain full untruncated text
    assert result_slide.notes == long_summary.strip()
    assert len(result_slide.notes) > 200

    # Test that short alt text is not truncated — use nested table to force image path
    table_nested_for_img = table_maker(
        html=E.div(E.table(E.tr(E.td(E.table(E.tr(E.td("data"))))))),
        caption="",
        real_alt_text=True,
    )
    slides_with_short_alt = [
        pptify_book.TableSlideContent(
            title="Short Table",
            os_table=table_nested_for_img,
        ),
    ]
    results = list(pptify_book.handle_tables(slides_with_short_alt, Path("/resources"), []))
    assert len(results) == 1
    result_slide = results[0]
    assert isinstance(result_slide, pptify_book.FigureSlideContent)
    # Alt should not be truncated since it's short
    assert len(result_slide.alt) < 200
    assert not result_slide.alt.endswith("...")
    # Notes should not contain full text
    assert result_slide.notes is None

    # Test table without thead (no headers)
    table_no_headers = table_maker(
        html=E.div(
            E.table(
                E.tr(E.td("Data 1"), E.td("Data 2")),
                E.tr(E.td("Data 3"), E.td("Data 4"))
            )
        ),
        caption="",
        real_alt_text=True,
    )
    alt_text_no_headers = table_no_headers.get_alt_text("Table 3")
    assert "Table 3" in alt_text_no_headers
    assert i18n["row"].format(i=1, data="Data 1, Data 2") in alt_text_no_headers
    assert i18n["row"].format(i=2, data="Data 3, Data 4") in alt_text_no_headers
    # Should not include columns header since there's no thead
    columns_prefix = i18n["columns"].split("{")[0]
    assert columns_prefix not in alt_text_no_headers

    # Test guess_str_len_html
    elem = E.div(E.span(E.span("test")))
    list(elem)[0].text = "ing  "
    assert "".join(elem.itertext(None)) == "ing  test"
    # Should replace double space with one, meaning length of 8
    assert pptify_book.guess_str_len_html(elem) == 8
    
    # Test to_slide_safe
    elem = E.div(E.span(E.div("test")))
    assert etree.tostring(pptify_book.to_slide_safe(elem), encoding="unicode") == '<span xmlns="http://www.w3.org/1999/xhtml"><span><span>test</span></span></span>'

    mocker.stopall()


def test_slide_transformations(mocker, tmp_path):
    namespace = "http://www.w3.org/1999/xhtml"
    E = ElementMaker(namespace=namespace, nsmap={None: namespace})
    pptify_book.configure_i18n("en")

    def shape_maker(*, spec=None):
        shape = unittest.mock.Mock(spec=spec)
        shape.title = mocker.stub()
        return shape

    def slide_maker(*, shapes=[]):
        slide = mocker.stub()
        slide.shapes = shapes
        return slide
    
    class MockShapeCollection:
        def __init__(self, title, shapes):
            self.title = title
            self.shapes = shapes
        
        def __getitem__(self, idx):
            return self.shapes[idx]
    
    # fix_image_alt_text should remove image paths from the alt text
    fake_picture_elem = E.span(descr="Some alt text  ./image.png")
    picture_shape_stub = shape_maker(spec=pptify_book.Picture)
    picture_shape_stub.element = fake_picture_elem
    slides = [slide_maker(shapes=[picture_shape_stub])]
    slides = pptify_book.fix_image_alt_text(slides)
    slides = list(slides)
    assert fake_picture_elem.get("descr") == "Some alt text"

    # fix_image_aspect_ratio should correct shape dimensions to match image
    # Case 1: wider image (landscape) in a square-ish shape
    wide_picture = shape_maker(spec=pptify_book.Picture)
    wide_picture.image = mocker.stub()
    wide_picture.image.size = (800, 400)  # 2:1 aspect
    wide_picture.width = 1000
    wide_picture.height = 1000
    wide_picture.top = 100
    wide_picture.left = 100
    slides = [slide_maker(shapes=[wide_picture])]
    slides = list(pptify_book.fix_image_aspect_ratio(slides))
    assert wide_picture.height == 500
    assert wide_picture.top == 350  # centered: 100 + (1000 - 500) // 2
    assert wide_picture.width == 1000  # unchanged

    # Case 2: taller image (portrait) in a square-ish shape
    tall_picture = shape_maker(spec=pptify_book.Picture)
    tall_picture.image = mocker.stub()
    tall_picture.image.size = (400, 800)  # 1:2 aspect
    tall_picture.width = 1000
    tall_picture.height = 1000
    tall_picture.top = 100
    tall_picture.left = 100
    slides = [slide_maker(shapes=[tall_picture])]
    slides = list(pptify_book.fix_image_aspect_ratio(slides))
    assert tall_picture.width == 500
    assert tall_picture.left == 350  # centered: 100 + (1000 - 500) // 2
    assert tall_picture.height == 1000  # unchanged

    # Case 3: non-Picture shapes should be left alone
    non_picture = shape_maker()
    non_picture.width = 1000
    non_picture.height = 500
    slides = [slide_maker(shapes=[non_picture])]
    slides = list(pptify_book.fix_image_aspect_ratio(slides))
    assert non_picture.width == 1000
    assert non_picture.height == 500

    # adjust_figure_caption_font should set the font size of captions
    fake_figure_title = shape_maker()
    fake_figure_title.title.text = "Figure 1"
    fake_caption = shape_maker()
    fake_caption.text_frame = mocker.stub()
    fake_para = mocker.stub()
    fake_caption.text_frame.paragraphs = [fake_para]
    fake_para.font = mocker.stub()
    fake_para.font.size = None
    fake_slide = slide_maker()
    fake_slide.shapes = MockShapeCollection(fake_figure_title, [fake_caption])
    slides = [fake_slide]
    slides = pptify_book.adjust_figure_caption_font(slides)
    slides = list(slides)
    # Verify it is set
    assert fake_para.font.size is not None

    # fix_namespaces should define a14 namespace on a14:m (math drawing element)
    sim_pandoc_output = """<root><a14:m><text>test<nested>element</nested></text></a14:m></root>"""
    expected = """<root><a14:m xmlns:a14="http://schemas.microsoft.com/office/drawing/2010/main"><text>test<nested>element</nested></text></a14:m></root>"""
    elem = etree.fromstring(sim_pandoc_output, etree.XMLParser(recover=True))
    pptify_book.fix_namespaces(elem)
    serialized = etree.tostring(elem, encoding="unicode")
    assert serialized == expected

    # is_slide_filename should only return true for slide files
    expected = [
        ("presentation.xml", False),
        (".../slides/slide1.xml", True),
        (".../slides/slide2.xml", True),
        (".../slides/slide_not_a_slide1.xml", False),
    ]
    filenames = tuple(zip(*expected))[0]
    result = [(n, pptify_book.is_slide_filename(n)) for n in filenames]
    assert result == expected

    # insert_cover_image should insert cover image on first slide
    mock_pres = mocker.stub()
    mock_pres.slide_height = 10000
    mock_pres.slide_width = 2000
    mock_last_slide_layout = mocker.stub()
    mock_last_slide_layout.name = "Last Slide"
    mock_pres.slide_layouts = [mock_last_slide_layout]
    mock_slide = mocker.stub()
    mock_shapes = mock_slide.shapes = mocker.stub()
    mock_picture = mocker.stub()
    mock_picture.width = 100
    mock_picture.element = mocker.stub()
    mock_picture.left = None
    mock_picture.name = None
    mock_descr_elem = mocker.stub()
    mock_set_descr = mock_descr_elem.set = mocker.stub()
    mock_picture.element.xpath = lambda *_: [mock_descr_elem]
    mock_add_picture = mock_shapes.add_picture = mocker.stub()
    mock_shapes.add_picture.return_value = mock_picture
    mock_slides = [mock_slide]
    mock_pres.slides = mocker.stub()
    type(mock_pres.slides).__getitem__ = mock_slides.__getitem__
    mock_pres.slides.add_slide = mocker.stub()
    
    pptify_book.insert_cover_image(mock_pres, "test_image.png")
    mock_add_picture.assert_called_once_with(
        "test_image.png",
        height=3200400,
        left=0,
        top=-1593057
    )
    mock_set_descr.assert_called_once_with("descr", "Cover image")
    assert mock_picture.left == round(mock_pres.slide_width / 2 - mock_picture.width / 2)
    assert mock_picture.name == "Cover Image"

    fix_image_alt_text_stub = mocker.patch("bakery_scripts.pptify_book.fix_image_alt_text")
    fix_image_aspect_ratio_stub = mocker.patch("bakery_scripts.pptify_book.fix_image_aspect_ratio")
    adjust_figure_caption_font_stub = mocker.patch("bakery_scripts.pptify_book.adjust_figure_caption_font")
    fix_image_alt_text_stub.start()
    fix_image_aspect_ratio_stub.start()
    adjust_figure_caption_font_stub.start()
    pptify_book.slides_post_process(mock_pres)
    fix_image_alt_text_stub.assert_called_once()
    fix_image_aspect_ratio_stub.assert_called_once()
    adjust_figure_caption_font_stub.assert_called_once()
    mock_pres.slides.add_slide.assert_called_once()
    mocker.stopall()

    # _apply_table_font_size should set para.font.size on all table paragraphs
    fake_para = mocker.stub()
    fake_para.font = mocker.stub()
    fake_para.font.size = None
    fake_cell = mocker.stub()
    fake_cell.text_frame = mocker.stub()
    fake_cell.text_frame.paragraphs = [fake_para]
    fake_row = mocker.stub()
    fake_row.cells = [fake_cell]
    fake_table_shape = mocker.stub()
    fake_table_shape.has_table = True
    fake_table_shape.table = mocker.stub()
    fake_table_shape.table.rows = [fake_row]
    fake_slide_for_font = mocker.stub()
    fake_slide_for_font.shapes = [fake_table_shape]
    pptify_book._apply_table_font_size(fake_slide_for_font, 11)
    assert fake_para.font.size == pptify_book.pptx.util.Pt(11)

    # slides_post_process should call _apply_table_font_size for HTMLTableSlideContent with font_size_pt
    apply_font_stub = mocker.patch("bakery_scripts.pptify_book._apply_table_font_size")
    mocker.patch("bakery_scripts.pptify_book.fix_image_alt_text", return_value=iter([]))
    mocker.patch("bakery_scripts.pptify_book.fix_image_aspect_ratio", return_value=iter([]))
    mocker.patch("bakery_scripts.pptify_book.adjust_figure_caption_font", return_value=iter([]))
    mock_slide_title = mocker.stub()
    mock_slide_content0 = mocker.stub()
    mock_slide_content1 = mocker.stub()
    mock_pres2 = mocker.stub()
    mock_pres2.slides = mocker.stub()
    type(mock_pres2.slides).__getitem__ = [mock_slide_title, mock_slide_content0, mock_slide_content1].__getitem__
    mock_last_layout2 = mocker.stub()
    mock_last_layout2.name = "Last Slide"
    mock_pres2.slide_layouts = [mock_last_layout2]
    mock_pres2.slides.add_slide = mocker.stub()
    slide_contents_with_font = [
        pptify_book.HTMLTableSlideContent(title="T1", html=E.table(E.tr(E.td("x"))), font_size_pt=11),
        pptify_book.HTMLTableSlideContent(title="T2", html=E.table(E.tr(E.td("y"))), font_size_pt=None),
    ]
    pptify_book.slides_post_process(mock_pres2, slide_contents=slide_contents_with_font)
    # Only content[0] has font_size_pt set; it maps to pres.slides[0+1] = mock_slide_content0
    apply_font_stub.assert_called_once_with(mock_slide_content0, 11)
    mocker.stopall()

    # Test try_find_nearest_sm
    assert pptify_book.try_find_nearest_sm(E.div()) == "N/A"
    assert pptify_book.try_find_nearest_sm(E.div(**{"data-sm": "1"})) == "1"
    parent_div = E.div(**{"data-sm": "20"})
    child_div = E.div()
    parent_div.append(child_div)
    assert pptify_book.try_find_nearest_sm(child_div) == "20"
    child_div.set("data-sm", "30")
    assert pptify_book.try_find_nearest_sm(child_div) == "30"

    resource_src = tmp_path / "src"
    resource_src.touch()
    resource_dst = resource_src.with_suffix(".jpg")
    existing_renamed_resource = tmp_path / "existing.jpg"
    existing_renamed_resource.touch()

    # Test rename_images_to_type
    get_mime_type_stub = mocker.patch("bakery_scripts.pptify_book.get_mime_type")
    os_link_stub = mocker.patch("bakery_scripts.pptify_book.os.link")
    get_mime_type_stub.start()
    os_link_stub.start()
    slide_contents = [
        pptify_book.FigureSlideContent(
            title="Figure 1",
            src=str(resource_src),
            alt="",
            caption=""
        ),
        pptify_book.FigureSlideContent(
            title="Figure 2",
            src=str(existing_renamed_resource),
            alt="",
            caption=""
        )
    ]
    get_mime_type_stub.return_value = "image/jpeg"
    resource_dir = tmp_path
    result = list(pptify_book.rename_images_to_type(slide_contents, resource_dir))
    assert result == [
        pptify_book.FigureSlideContent(
            title="Figure 1",
            notes=None,
            src=str(resource_dst),
            alt="",
            caption=""
        ),
        pptify_book.FigureSlideContent(
            title="Figure 2",
            notes=None,
            src=str(existing_renamed_resource),
            alt="",
            caption=""
        )
    ]
    os_link_stub.assert_called_once_with(resource_src, resource_dst)

    # Test rename_images_to_type when no action should be taken
    resource_dst.touch()
    os_link_stub.reset_mock()
    get_mime_type_stub.return_value = ""
    slide_contents_with_typed_image = slide_contents + [
        pptify_book.FigureSlideContent(
            title="Figure 3",
            notes=None,
            src=str(resource_dst),
            alt="",
            caption=""
        ) 
    ]
    result = list(pptify_book.rename_images_to_type(slide_contents_with_typed_image, resource_dir))
    assert result == [
        pptify_book.FigureSlideContent(
            title="Figure 1",
            notes=None,
            src=str(resource_src),
            alt="",
            caption=""
        ),
        pptify_book.FigureSlideContent(
            title="Figure 2",
            notes=None,
            src=str(existing_renamed_resource),
            alt="",
            caption=""
        ),
        pptify_book.FigureSlideContent(
            title="Figure 3",
            notes=None,
            src=str(resource_dst),
            alt="",
            caption=""
        )
    ]
    os_link_stub.assert_not_called()

    slide_contents = [
        pptify_book.HTMLTableSlideContent(
            title="Table",
            html=E.table(E.tr(E.td("stuff"))),
            caption="Test"
        )
    ]
    slides_etree = pptify_book.slide_contents_to_html("test_table", "subtitle", slide_contents)
    assert slides_etree.xpath('//*[local-name() = "caption"]/parent::*')[0].tag == "{http://www.w3.org/1999/xhtml}table"
    mocker.stopall()


def test_ppt_image_transforms(mocker):
    namespace = "http://www.w3.org/1999/xhtml"
    E = ElementMaker(namespace=namespace, nsmap={None: namespace})
    img = Image.new("RGB", (100, 100), (0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rectangle((20, 20, 40, 40), (255, 255, 255))
    cropped = pptify_book.auto_crop_img(img)
    assert img.size != cropped.size
    assert cropped.size == (21, 21)

    img = Image.new("RGB", (100, 100), (0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.line([(5, 5), (10, 10)], (255, 255, 255))
    draw.line([(25, 5), (50, 10)], (255, 255, 255))
    cropped = pptify_book.auto_crop_img(img)
    assert img.size != cropped.size
    assert cropped.size == (46, 6)

    with io.BytesIO() as img_file:
        img.save(img_file, "JPEG")
        img_file.seek(0)
        img_bytes = img_file.read()

    imgkit_from_string_stub = mocker.patch("bakery_scripts.pptify_book.imgkit.from_string")
    imgkit_from_string_stub.return_value = img_bytes
    imgkit_from_string_stub.start()
    xhtml = E.html()
    result = pptify_book.xhtml_to_img(xhtml)
    imgkit_from_string_stub.assert_called_once_with(
        etree.tostring(xhtml, encoding="unicode"),
        None,
        css=[],
        options={
            "format": "png",
            "log-level": "warn",
            "quality": "100",
            "enable-local-file-access": "",
        },
    )
    assert result.size == img.size

    imgkit_from_string_stub.reset_mock()
    result = pptify_book.xhtml_to_img(xhtml)
    imgkit_from_string_stub.assert_called_once_with(
        etree.tostring(xhtml, encoding="unicode"),
        None,
        css=[],
        options={
            "format": "png",
            "log-level": "warn",
            "quality": "100",
            "enable-local-file-access": "",
        },
    )
    assert result.size == img.size

    imgkit_from_string_stub.reset_mock()
    convert_math_stub = mocker.patch("bakery_scripts.pptify_book.mathml2png.convert_math")
    convert_math_stub.start()
    img = E.img(src="../resources/fake-image")
    table = E.table(
        E.tr(
            E.td("test"),
            E.td(img)
        )
    )
    document_dir, resource_dir = Path("/IO_LINKED"), Path("/resource_dir")
    result = pptify_book.element_to_image(table, document_dir, resource_dir, [])
    assert img.get("src") == "/resources/fake-image"
    convert_math_stub.assert_called_once_with([], resource_dir, use_svg=True)

    imgkit_from_string_stub.reset_mock()
    class FakeTable:
        element = E.div(
           table,
            E.div("Caption and stuff")
        )
        def get_doc_dir(self):
            return document_dir
    
    os_table = FakeTable()
    result = pptify_book.os_table_to_image(os_table, resource_dir, [])
    expected_elem = E.div(table)
    imgkit_from_string_stub.assert_called_once_with(
        etree.tostring(expected_elem, encoding="unicode"),
        None,
        css=[],
        options={
            "format": "png",
            "log-level": "warn",
            "quality": "100",
            "enable-local-file-access": "",
        },
    )
    mocker.stopall()


def test_pptify_table_helpers():
    """Unit tests for table helper functions: _extract_table_data, _estimate_height,
    _fits_on_slide, _find_font_pt."""
    namespace = "http://www.w3.org/1999/xhtml"
    E = ElementMaker(namespace=namespace, nsmap={None: namespace})
    pptify_book.configure_i18n("en")

    # _extract_table_data should return cell text as list-of-rows
    table_elem = E.table(
        E.thead(E.tr(E.th("Col A"), E.th("Col B"))),
        E.tbody(
            E.tr(E.td("R1C1"), E.td("R1C2")),
            E.tr(E.td("R2C1"), E.td("R2C2")),
        ),
    )
    data = pptify_book._extract_table_data(table_elem)
    assert data == [
        ["Col A", "Col B"],
        ["R1C1", "R1C2"],
        ["R2C1", "R2C2"],
    ]

    # _estimate_height should return a positive number for non-empty tables
    height = pptify_book._estimate_height(data, 18)
    assert height > 0
    # Larger font → taller table
    assert pptify_book._estimate_height(data, 18) > pptify_book._estimate_height(data, 9)
    # More rows → taller table
    data_many = data * 10
    assert pptify_book._estimate_height(data_many, 18) > pptify_book._estimate_height(data, 18)

    # _fits_on_slide: tiny table fits, huge table doesn't
    tiny_data = [["x", "y"]]
    assert pptify_book._fits_on_slide(tiny_data, 18)
    huge_data = [["Very long content in this cell " * 5, "More content \n\n" * 5]] * 30
    assert not pptify_book._fits_on_slide(huge_data, 9)

    # _find_font_pt: returns a candidate for a fitting table, None for one that never fits
    assert pptify_book._find_font_pt(tiny_data) is not None
    result = pptify_book._find_font_pt(tiny_data)
    assert result in pptify_book._FONT_SIZE_CANDIDATES
    assert pptify_book._find_font_pt(huge_data) is None

    # split_table_by_rows: no-tbody branch (body rows are direct children of table)
    # The branch filters out thead rows by identity so only the body rows are chunked.
    body_row_elems = [E.tr(E.td(f"R{i}C1"), E.td(f"R{i}C2")) for i in range(10)]
    thead_row_elem = E.tr(E.th("H1"), E.th("H2"))
    no_tbody_table = E.table(E.thead(thead_row_elem), *body_row_elems)
    no_tbody_os_table = pptify_book.Table(E.div(no_tbody_table))
    no_tbody_os_table.get_caption = lambda: ""
    chunks = pptify_book.split_table_by_rows(no_tbody_os_table, "Test Table")
    # 10 rows with max_rows=8 → 2 chunks
    assert len(chunks) == 2
    assert all(isinstance(c, pptify_book.HTMLTableSlideContent) for c in chunks)
    assert chunks[0].title == "Test Table (1 of 2)"
    assert chunks[1].title == "Test Table (2 of 2)"
    ns = {"h": "http://www.w3.org/1999/xhtml"}
    # Header row is repeated in each chunk
    for chunk in chunks:
        assert chunk.html.xpath(".//h:thead/h:tr", namespaces=ns)

    # split_table_by_rows: no body rows → len(chunks) <= 1 → single HTMLTableSlideContent
    header_only_table = E.table(E.thead(E.tr(E.th("H1"), E.th("H2"))))
    header_only_os_table = pptify_book.Table(E.div(header_only_table))
    header_only_os_table.get_caption = lambda: ""
    chunks = pptify_book.split_table_by_rows(header_only_os_table, "Header Only")
    assert len(chunks) == 1
    assert isinstance(chunks[0], pptify_book.HTMLTableSlideContent)
    assert chunks[0].title == "Header Only"


def test_pptify_book(mocker, tmp_path):
    input_baked_xhtml = Path(TEST_DATA_DIR) / "collection.mathified.xhtml"
    resource_dir = tmp_path / "resources"
    reference_doc = Path(__file__).parent.parent / "scripts" / "ppt" / "custom-reference-en.pptx"
    cover_image = Path(TEST_DATA_DIR) / "fffe62254ef635871589a848b65db441318171eb"
    resource_dir.mkdir(parents=True)
    args = [
        "",
        str(input_baked_xhtml),
        str(resource_dir),
        str(reference_doc),
        str(cover_image),
        "css-file",
        f"{tmp_path}/ppt-{{slug}}.{{extension}}",
        "en",
    ]

    mocker.patch("sys.argv", args)
    slide_contents_to_html_stub = mocker.patch("bakery_scripts.pptify_book.slide_contents_to_html")
    slides_etree_to_ppt_stub = mocker.patch("bakery_scripts.pptify_book.slides_etree_to_ppt")
    pres_stub = mocker.patch("bakery_scripts.pptify_book.pptx.Presentation")
    slides_post_process_stub = mocker.patch("bakery_scripts.pptify_book.slides_post_process")
    insert_cover_image_stub = mocker.patch("bakery_scripts.pptify_book.insert_cover_image")
    fix_pptx_file_stub = mocker.patch("bakery_scripts.pptify_book.fix_pptx_file")
    path_rename_stub = mocker.patch("bakery_scripts.pptify_book.Path.rename")
    path_exists_stub = mocker.patch("bakery_scripts.pptify_book.Path.exists")
    # Mock pipeline stages so materializing slide_contents doesn't trigger
    # real font loading, image rendering, or file I/O
    mocker.patch("bakery_scripts.pptify_book.handle_tables", side_effect=lambda sc, *a: sc)
    mocker.patch("bakery_scripts.pptify_book.rename_images_to_type", side_effect=lambda sc, *a: sc)
    pptify_book.main()

    chapter_count = 16

    assert slide_contents_to_html_stub.call_count == chapter_count
    assert slides_etree_to_ppt_stub.call_count == chapter_count
    for call_args in slides_etree_to_ppt_stub.call_args_list:
        assert str(call_args.args[1]).endswith(".html")
        assert str(call_args.args[2]).endswith(".pptx")
        assert call_args.args[3] == resource_dir
        assert call_args.args[4] == reference_doc
    assert pres_stub.call_count == chapter_count
    assert slides_post_process_stub.call_count == chapter_count
    assert insert_cover_image_stub.call_count == chapter_count
    assert path_rename_stub.call_count == chapter_count
    assert path_exists_stub.call_count == chapter_count
    assert fix_pptx_file_stub.call_count == chapter_count


def test_ppt_utils(mocker):
    namespace = "http://www.w3.org/1999/xhtml"
    E = ElementMaker(namespace=namespace, nsmap={None: namespace})
    elem = E.div("some")
    elem = pptify_book._append_title_suffix(elem, " cool text")
    text = pptify_book.get_elem_text(elem)
    assert text == "some cool text"
    elem = E.div(E.span('This is a span'), E.span("a span with"))
    elem = pptify_book._append_title_suffix(elem, " cool text")
    text = pptify_book.get_elem_text(elem)
    assert text == "This is a spana span with cool text"
    assert elem.text is None
    last = list(elem.iterchildren())[-1]
    assert last.tag.endswith("span")
    assert last.tail == " cool text"

    elem = pptify_book.Element(E.table(E.th()))
    assert not pptify_book.has_complex_rowspan(elem)
    elem = pptify_book.Element(E.table(E.th(rowspan="3")))
    assert pptify_book.has_complex_rowspan(elem)
    # with pytest.raises(ValueError):
    elem = pptify_book.Element(E.table(E.th(rowspan="a")))
    assert not pptify_book.has_complex_rowspan(elem)


def test_excepthook(capsys):
    local = excepthook.Local("token", "secret123")
    assert isinstance(local.safe_value, str)
    assert len(local.safe_value) == 24
    assert local.safe_value == excepthook._safe_value(local.name, local.value)


    # Test secret detection
    assert excepthook._looks_like_secret("password", "123456") is True
    assert excepthook._looks_like_secret("test", "safe_value") is False
    
    # Test with different patterns
    assert excepthook._looks_like_secret(
        "bearer_token", "Bearer abc123"
    ) is True
    assert excepthook._looks_like_secret(
        "jwt", "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    ) is True
    assert excepthook._looks_like_secret(
        "out_path", "book.linked.xhtml"
    ) is False


    # test_default_handle_locals
    from lxml import etree
    locals_list = [
        excepthook.Local("secret_key", "123"),
        excepthook.Local("public_var", "456"),
        excepthook.Local("sentence", "I am a sentence."),
        excepthook.Local("other_public_var", dict(secret="hi", x=1, y=2)),
        excepthook.Local("node", etree.Element("sample", **{"data-sm": "sm"})),
        excepthook.Local("list", ["bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"]),
        excepthook.Local("something", repr({"super_secret_value": "1"})),
        excepthook.Local("long_string", "1" * 1000),
    ]
    excepthook.default_handle_locals(locals_list)
    captured = capsys.readouterr()
    assert captured.err.splitlines() == [
        "Local Variables:",
        "    secret_key = '************************'",
        "    public_var = '456'",
        "    sentence = 'I am a sentence.'",
        "    other_public_var = {'secret': '************************', 'x': 1,"
        " 'y': 2}",
        "    node = {'tag': 'sample', 'nearest-data-sm': 'sm'}",
        "    list = ['************************']",
        "    something = '************************'",
        "    long_string = "
        "'1111111111111111111111111111111111111111111111111111111111111111111"
        "11111111111111111111111111111111111111111111111111111111111111111111"
        "11111111111111111111111111111111111111111111111111111111111111111111"
        "11111111111111111111111111111111111111111111111111111111111111111111"
        "11111111111111111111111111111111111111111111111111111111111111111111"
        "11111111111111111111111111111111111111111111111111111111111111111111"
        "11111111111111111111111111111111111111111111111111111111111111111111"
        "111111111111111111111111..."
    ]


    # test_attach_detach
    class MockSys:
        __slots__ = ("excepthook",)
    def stub1(*args):
        return None
    def stub2(*args):
        return None
    mock_sys = MockSys()
    mock_sys.excepthook = stub1
    hook_group = excepthook.HookAttachmentGroup(stub2).attach(mock_sys)
    assert mock_sys.excepthook == stub2
    hook_group.detach(mock_sys)
    assert mock_sys.excepthook == stub1
    mock_sys.excepthook = stub1
    excepthook.attach(mock_sys)
    assert mock_sys.excepthook != stub1
    excepthook.detach(mock_sys)
    assert mock_sys.excepthook == stub1
    with excepthook.attach_hook(stub2, mock_sys):
        assert mock_sys.excepthook == stub2
    assert mock_sys.excepthook == stub1
    
    class MockCode:
        """Simple mock code object"""
        def __init__(
            self,
            filename='<string>',
            name='mock_function',
            lineno=42
        ):
            self.co_filename = filename
            self.co_name = name
            self.lineno = lineno
    
    class MockFrame:
        """Simple mock frame"""
        def __init__(
            self,
            filename='<string>',
            name='mock_function',
            lineno=42,
            locals_=None
        ):
            self.f_code = MockCode(
                filename=filename,
                name=name,
                lineno=lineno,
            )
            self.f_locals = locals_ or {}

    class MockTraceback:
        """Mock traceback that implements the required API"""
        def __init__(self, next_tb=None):
            self.tb_next = next_tb
        
        @property
        def __traceback__(self):
            return None
            
        @property
        def tb_frame(self):
            return MockFrame()
        
        @property
        def tb_lineno(self):
            return 10

    excepthook._handle_tracebacks([MockTraceback()], excepthook.default_handle_locals)

    # Capture output and verify it was called correctly
    captured = capsys.readouterr()
    
    assert captured.err.splitlines() == [
        '',
        '### Stack Frame 1 ###',
        'Function: mock_function',
        'File: <string>, Line 10',
    ]


@pytest.fixture
def smart_copy_temp_dir(tmp_path) -> tuple[Path, Path]:
    """Fixture that creates source and destination directories."""
    src = tmp_path / 'src'
    dst = tmp_path / 'dst'
    src.mkdir(parents=True, exist_ok=True)
    return src, dst


def test_smart_copy_single_html_file(smart_copy_temp_dir, mocker, capsys):
    src_root, dst_root = smart_copy_temp_dir

    _ = [p.mkdir(parents=True, exist_ok=True) for p in (src_root, dst_root)]
    
    """Test copying a single HTML file without dependencies."""
    test_file = src_root / "index.html"
    test_file.write_text("<html><body>Hello</body></html>")

    copy2_mock = mocker.patch(
        'bakery_scripts.smart_copy.shutil.copy2',
        wraps=smart_copy.shutil.copy2,
    )

    smart_copy.copy_with_deps(
        test_file,
        src_root,
        dst_root
    )
        
    copy2_mock.assert_not_called()
    expected_dst = dst_root / "index.html"
    assert expected_dst.exists()
    assert expected_dst.read_text() == "<html><body>Hello</body></html>"
    captured = capsys.readouterr()
    assert captured.err == "[WARNING] Assuming we are running on local\n"


def test_smart_copy_recursive_dependencies(capsys, smart_copy_temp_dir, mocker):
    """Test recursive copying with multiple levels of dependencies."""
    src_root, dst_root = smart_copy_temp_dir

    # Create directory structure
    images_dir = src_root / "images"
    css_dir = src_root / "css"
    
    html_content = """
    <html>
        <head>
           <link rel="stylesheet" type="text/css" href="css/subfolder/style.css" /> 
        </head>
        <body>
            <img src="images/subfolder/image2.png" />
            <img src="images/image1.png" />
            <iframe src="../resources/secondary.html"></iframe>
        </body>
    </html>
    """

    secondary_html_content = """
    <html>
        <head>
        </head>
        <body>
            <img src="images/image3.png" />
        </body>
    </html>
    """

    paths = [
        (src_root / "main.html", html_content),
        (src_root / "secondary.html", secondary_html_content),
        (images_dir / "image1.png", b"image content 1"),
        (images_dir / "subfolder" / "image2.png", b"image content 2"),
        (images_dir / "image3.png", b"image content 3"),
        (css_dir / "subfolder" / "style.css", "<style>/* styles */</style>")
    ]

    for path, content in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        
        if isinstance(content, str):
            content = content.encode("utf-8")
            
        path.write_bytes(content)

    assert [(p, p.exists()) for p, _ in paths] == [(p, True) for p, _ in paths]

    copy2_mock = mocker.patch(
        "bakery_scripts.smart_copy.shutil.copy2",
        wraps=smart_copy.shutil.copy2
    )

    smart_copy.copy_with_deps(
        src_root / "main.html",
        src_root,
        dst_root
    )

    # Verify files were copied correctly
    expected_files = [dst_root / path.relative_to(src_root) for path, _ in paths]
    iframe_files = ("secondary.html", "image3.png")
    for expected_file in expected_files:
        assert expected_file.name in iframe_files or expected_file.exists()

    # Does not copy iframe files or the input html document
    assert copy2_mock.call_count == len(paths) - len(iframe_files) - 1
    captured = capsys.readouterr()
    err_lines = captured.err.splitlines()
    assert len(err_lines) == 4
    dst = dst_root / "main.html"
    tree = etree.parse(str(dst))
    assert tree.xpath('//*[local-name()="iframe"][@src]/@src') == [
        "./resources/secondary.html"
    ]


    mock_environ = {
        "CODE_VERSION": "dummy",
        "PREVIEW_APP_URL_PREFIX": "archive",
    }
    mocker.patch("os.environ", mock_environ)
    smart_copy.copy_with_deps(
        src_root / "main.html",
        src_root,
        dst_root
    )

    dst = dst_root / "main.html"
    tree = etree.parse(str(dst))
    assert tree.xpath('//*[local-name()="iframe"][@src]/@src') == [
        "https://openstax.org/archive/dummy/resources/secondary.html"
    ]    


def test_smart_copy_http_links(smart_copy_temp_dir, mocker):
    """Test that HTTP links are ignored but local resources are copied."""
    src_root, dst_root = smart_copy_temp_dir

    html_content = """
    <html>
        <head>
            <link href="http://example.com/style.css"/>
            <link href="/css/local.css"/>
        </head>
        <body>
            <img src="http://example.com/image.jpg"/>
            <img src="images/local_image.png"/>
        </body>
    </html>
    """

    (src_root / "page.html").write_text(html_content)

    images_dir = src_root / "images"
    images_dir.mkdir()
    (images_dir / "local_image.png").touch()

    css_dir = src_root / "css"
    css_dir.mkdir()
    (css_dir / "local.css").write_text("/* local styles */")

    smart_copy.copy_with_deps(src_root / "page.html", src_root, dst_root)

    # Verify only local resources were copied
    expected_copied_files = [
        dst_root / "page.html",  # Original HTML file
        dst_root / "images" / "local_image.png",
        dst_root / "css" / "local.css"
    ]
    
    for f in expected_copied_files:
        assert f.exists()


def test_smart_copy_missing_file(smart_copy_temp_dir, mocker):
    """Test handling of missing source files."""
    src_root, dst_root = smart_copy_temp_dir

    with pytest.raises(OSError):
        smart_copy.copy_with_deps(
            src_root / 'nonexistent.html', src_root, dst_root
        )


def test_smart_copy_archive_url(mocker):
    get = smart_copy.get_archive_url_formatter()
    url = get("test")
    assert url == "./test"

    mock_environ = {"CODE_VERSION": "dummy"}
    mocker.patch("os.environ", mock_environ)
    with pytest.raises(AssertionError):
        smart_copy.get_archive_url_formatter()

    mock_environ = {
        "CODE_VERSION": "dummy",
        "PREVIEW_APP_URL_PREFIX": "archive",
        "CORGI_CLOUDFRONT_URL": "http://example.com",
    }
    mocker.patch("os.environ", mock_environ)
    get = smart_copy.get_archive_url_formatter()
    assert get("test") == "http://example.com/archive/dummy/test"

    mock_environ = {
        "CODE_VERSION": "dummy",
        "PREVIEW_APP_URL_PREFIX": "archive",
    }
    mocker.patch("os.environ", mock_environ)
    get = smart_copy.get_archive_url_formatter()
    assert get("test") == "https://openstax.org/archive/dummy/test"

    mock_environ = {
        "CODE_VERSION": "dummy",
        "PREVIEW_APP_URL_PREFIX": "archive",
        "PREVIEW_APP_BASE_URL": "https://example.com"
    }
    mocker.patch("os.environ", mock_environ)
    get = smart_copy.get_archive_url_formatter()
    assert get("test") == "https://example.com/archive/dummy/test"


def test_smart_copy_main(smart_copy_temp_dir, mocker):
    """Test the main function's behavior."""
    src_root, dst_root = smart_copy_temp_dir
    html_file = src_root / "test.html"
    html_file.write_text("<html></html>")
    dst = dst_root / "test.html"

    mock_argv = ['script.py', str(html_file), str(src_root), str(dst_root)]
    mocker.patch("sys.argv", mock_argv)

    mock_environ = {"PREVIEW_APP_URL_PREFIX": "PREVIEW_APP_URL_PREFIX"}
    mocker.patch("os.environ", mock_environ)

    copy2_mock = mocker.patch(
        "bakery_scripts.smart_copy.shutil.copy2",
        wraps=smart_copy.shutil.copy2
    )

    assert not dst.exists()
    smart_copy.main()

    assert dst.exists()
    copy2_mock.assert_not_called()
    


def test_print_customizations(tmp_path, mocker):
    book1_baked_content = """
        <html xmlns="http://www.w3.org/1999/xhtml" lang="en">
        <body itemscope="itemscope" itemtype="http://schema.org/Book">
        <div data-type="metadata" style="display: none;">
        <h1 data-type="document-title" itemprop="name">Book1</h1>
        <span data-type="slug" data-value="book1"></span>
        <span data-type="cnx-archive-uri"
            data-value="1ba7e813-2d8a-4b73-87a1-876cfb5e7b58@version"></span>
        </div>
        <nav id="toc">
            <h1 class="os-toc-title">Stuff</h1>
            <ol>
                <li cnx-archive-uri="" cnx-archive-shortid="" class="os-toc-unit" data-toc-type="unit">
                    <a href="#">
                        <span data-type="" itemprop="" class="os-text">Unit 1</span>
                    </a>
                    <ol class="os-unit">
                        <li class="os-toc-unit-page" cnx-archive-shortid="" cnx-archive-uri="page_1" data-toc-type="book-content" data-toc-target-type="intro">
                            <a href="#page_1">
                                <span data-type="" itemprop="" class="os-text">Page 1</span>
                            </a>
                        </li>

                        <li class="os-toc-chapter" cnx-archive-shortid="" cnx-archive-uri="" data-toc-type="chapter">
                            <a href="#chapTitle1">
                                <span class="os-text" data-type="" itemprop="">Chapter 1</span>
                            </a>
                            <ol class="os-chapter">
                                <li class="os-toc-chapter-page" cnx-archive-shortid="" cnx-archive-uri="page_2" data-toc-type="book-content" data-toc-target-type="numbered-section">
                                    <a href="#page_2">
                                        <span data-type="" itemprop="" class="os-text">Page 2</span>
                                    </a>
                                </li>
                            </ol>
                        </li>
                    </ol>
                </li>
                <li cnx-archive-uri="" cnx-archive-shortid="" class="os-toc-unit" data-toc-type="unit">
                    <a href="#">
                        <span data-type="" itemprop="" class="os-text">Unit 2</span>
                    </a>
                    <ol class="os-unit">
                        <li class="os-toc-chapter" cnx-archive-shortid="" cnx-archive-uri="" data-toc-type="chapter">
                            <a href="#chapTitle2">
                                <span class="os-text" data-type="" itemprop="">Chapter 2</span>
                            </a>
                            <ol class="os-chapter">
                                <li class="os-toc-chapter-page" cnx-archive-shortid="" cnx-archive-uri="page_3" data-toc-type="book-content" data-toc-target-type="numbered-section">
                                    <a href="#page_3">
                                        <span data-type="" itemprop="" class="os-text">Page 3</span>
                                    </a>
                                </li>
                                <li class="os-toc-chapter-page" cnx-archive-shortid="" cnx-archive-uri="page_4" data-toc-type="book-content" data-toc-target-type="numbered-section">
                                    <a href="#page_4">
                                        <span data-type="" itemprop="" class="os-text">Page 4</span>
                                    </a>
                                </li>
                            </ol>
                        </li>
                    </ol>
                </li>
            </ol>
        </nav>
        <div>
            <a data-check-rex-link="true" data-needs-rex-link="true">LINK 1</a>
            <iframe src="https://outside-the-page.com"><!-- no-selfclose --></iframe>
        </div>
        <div data-type="page" id="page_1">
            <div data-type="metadata" style="display: none;">
                <h1 data-type="document-title" itemprop="name">Page1</h1>
                <span data-type="canonical-book-uuid" data-value="1ba7e813-2d8a-4b73-87a1-876cfb5e7b58"/>
            </div>
            <a data-check-rex-link="true" data-needs-rex-link="true">LINK 1</a>
            <p><a id="l1"
                href="/contents/4aa9351c-019f-4c06-bb40-d58262ea7ec7"
                >Inter-book module link</a></p>
            <p><a id="l2"
                href="/contents/2e51553f-fde8-43a3-8191-fd8b493a6cfa#foobar"
                >Inter-book module link with fragment</a></p>
        </div>
        <div data-type="unit">
            <div data-type="document-title" id="unit1">Unit 1</div>
            <div data-type="chapter">
                <div data-type="document-title" id="chapTitle1">chapter 1</div>
                <div data-type="page" id="page_2" class="no-print">
                    <div data-type="metadata" style="display: none;">
                        <h1 data-type="document-title" itemprop="name">Page2</h1>
                        <span data-type="canonical-book-uuid" data-value="1ba7e813-2d8a-4b73-87a1-876cfb5e7b58"/>
                        <a data-check-rex-link="true" data-needs-rex-link="true">LINK 2</a>
                    </div>
                    <p><a id="l3"
                        href="/contents/9f049b16-15e9-4725-8c8b-4908a3e2be5e"
                        >Intra-book module link</a>
                    </p>
                </div>
            </div>
        </div>
        <div data-type="chapter">
            <div data-type="document-title" id="chapTitle2">chapter 2</div>
            <div data-type="page" id="page_3" class="no-print">
                <div data-type="metadata" style="display: none;">
                    <h1 data-type="document-title" itemprop="name">Page2</h1>
                    <span data-type="canonical-book-uuid" data-value="1ba7e813-2d8a-4b73-87a1-876cfb5e7b58"/>
                    <a data-check-rex-link="true" data-needs-rex-link="true">LINK 2</a>
                </div>
                <p><a id="l3"
                    href="/contents/9f049b16-15e9-4725-8c8b-4908a3e2be5e"
                    >Intra-book module link</a>
                </p>
            </div>
            <div data-type="page" id="page_4">
                <div data-type="metadata" style="display: none;">
                    <h1 data-type="document-title" itemprop="name">Page2</h1>
                    <span data-type="canonical-book-uuid" data-value="1ba7e813-2d8a-4b73-87a1-876cfb5e7b58"/>
                    <a data-check-rex-link="true" data-needs-rex-link="true">LINK 2</a>
                </div>
                <p><a id="l3"
                    href="/contents/9f049b16-15e9-4725-8c8b-4908a3e2be5e"
                    >Intra-book module link</a>
                </p>
            </div>
        </div>
        <div class="os-eob os-index-container" data-type="composite-page" data-uuid-key="index" id="composite-page-1" data-book-content="true">
            <h1 data-type="document-title">
                <span class="os-text">Index</span>
            </h1>
            <div data-type="metadata" style="display: none;">
                <h1 data-type="document-title" itemprop="name">Index</h1>
                <span data-type="revised" data-value="2025-05-21T14:35:53+00:00"/><span data-type="slug" data-value="algebra-1"/><div class="permissions">
                    <p class="license">
                    Licensed:
                    <a href="https://creativecommons.org/licenses/by-nc-sa/4.0/" itemprop="dc:license,lrmi:useRightsURL" data-type="license" target="_blank" rel="noopener nofollow">Creative Commons Attribution-NonCommercial-ShareAlike License</a>
                    </p>
                </div>
            </div>
        </div>
        <div class="os-eob os-index-container" data-type="composite-page" data-uuid-key="index" id="composite-page-2" data-book-content="true">
            <h1 data-type="document-title">
                <span class="os-text">Index</span>
            </h1>
            <div data-type="metadata" style="display: none;">
                <h1 data-type="document-title" itemprop="name">Index</h1>
                <span data-type="revised" data-value="2025-05-21T14:35:53+00:00"/><span data-type="slug" data-value="algebra-1"/><div class="permissions">
                    <p class="license">
                    Licensed:
                    <a href="https://creativecommons.org/licenses/by-nc-sa/4.0/" itemprop="dc:license,lrmi:useRightsURL" data-type="license" target="_blank" rel="noopener nofollow">Creative Commons Attribution-NonCommercial-ShareAlike License</a>
                    </p>
                </div>
            </div>
        </div>
        <div class="os-eob os-index-container" data-type="composite-page" data-uuid-key="not-index" id="composite-page-3" data-book-content="true">
            <h1 data-type="document-title">
                <span class="os-text">Not Index</span>
            </h1>
            <div data-type="metadata" style="display: none;">
                <h1 data-type="document-title" itemprop="name">Not Index</h1>
                <span data-type="revised" data-value="2025-05-21T14:35:53+00:00"/><span data-type="slug" data-value="algebra-1"/><div class="permissions">
                    <p class="license">
                    Licensed:
                    <a href="https://creativecommons.org/licenses/by-nc-sa/4.0/" itemprop="dc:license,lrmi:useRightsURL" data-type="license" target="_blank" rel="noopener nofollow">Creative Commons Attribution-NonCommercial-ShareAlike License</a>
                    </p>
                </div>
            </div>
        </div>
        </body>
        </html>
    """
    baked_content = tmp_path / "test.baked.xhtml"
    transformed = tmp_path / "print-ready.xhtml"
    baked_content.write_text(book1_baked_content)
    mocker.patch(
        "sys.argv", ["", str(baked_content), str(transformed)]
    )
    print_customizations.main()
    tree = etree.parse(baked_content)
    assert tree.xpath('//*[@data-type="page" and @id="page_2"]') != []
    assert tree.xpath('//*[@data-type="chapter"]//*[@id = "chapTitle1"]') != []
    assert [
        'Unit 1',
        'Page 1',
        'Chapter 1',
        'Page 2',
        'Unit 2',
        'Chapter 2',
        'Page 3',
        'Page 4',
        'Index',
        'Index',
        'Not Index'
    ] == tree.xpath(
        '//*[@class="os-text"]/text()'
    )
    assert 3 == len(tree.xpath('//*[@data-type="composite-page"]'))
    tree = etree.parse(transformed)
    assert tree.xpath('//*[@data-type="page" and @id="page_2"]/@id') == []
    assert tree.xpath('//*[@data-type="chapter"]//*[@id = "chapTitle1"]/@id') == []
    assert [
        'Unit 1',
        'Page 1',
        'Unit 2',
        'Chapter 2',
        'Page 4',
        'Index',
        'Index',
        'Not Index'
    ] == tree.xpath(
        '//*[@class="os-text"]/text()'
    )
    assert 3 == len(tree.xpath('//*[@data-type="composite-page"]'))

    # Should clean everything if all pages are marked as no-print
    tree = etree.parse(baked_content)
    for page in tree.xpath('//*[@data-type="page"]'):
        page.set("class", " ".join(set((page.get("class", ""), "no-print"))))
    tree.write(baked_content, encoding="utf-8")
    print_customizations.main()
    tree = etree.parse(transformed)
    assert tree.xpath('//*[@data-type="page"]/@id') == []
    assert [] == tree.xpath(
        '//*[@data-toc-type="unit"]//*[@class="os-text"]/text()'
    )

    # Should do nothing if there were no matching pages
    tree = etree.parse(baked_content)
    _ = [
        el.getparent().remove(el)
        for el in tree.xpath('//*[contains(@class, "no-print")]')
    ]
    tree.write(baked_content, encoding="utf-8")
    print_customizations.main()
    before = baked_content.read_bytes()
    after = transformed.read_bytes()
    assert before == after


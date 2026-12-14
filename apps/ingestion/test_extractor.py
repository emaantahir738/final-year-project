import tempfile

from pathlib import Path

import pymupdf

from django.test import SimpleTestCase

from apps.ingestion.services.extractor import extract_pdf


class PDFExtractorTests(SimpleTestCase):

    def setUp(self):

        self.directory = tempfile.TemporaryDirectory()

        self.addCleanup(
            self.directory.cleanup
        )

        self.file_path = (
            Path(self.directory.name)
            / "test_document.pdf"
        )

        with pymupdf.open() as pdf:

            page = pdf.new_page()

            page.insert_text(
                (72, 72),
                "Lecture 1",
                fontsize=18,
            )

            page.insert_text(
                (72, 120),
                "Introduction to Programming",
                fontsize=12,
            )

            # Intentionally blank page.
            pdf.new_page()

            page = pdf.new_page()

            page.insert_text(
                (72, 72),
                "Programming Fundamentals",
                fontsize=12,
            )

            pdf.set_toc([
                [1, "Lecture 1", 1],
                [1, "Lecture 2", 3],
            ])

            pdf.save(str(self.file_path))

    def test_all_physical_pages_are_extracted(self):

        result = extract_pdf(self.file_path)

        self.assertEqual(
            result["total_pages"],
            3,
        )

        self.assertEqual(
            len(result["pages"]),
            3,
        )

    def test_physical_page_numbers_are_correct(self):

        result = extract_pdf(self.file_path)

        numbers = [
            page["physical_page_number"]
            for page in result["pages"]
        ]

        self.assertEqual(
            numbers,
            [1, 2, 3],
        )

    def test_text_is_extracted(self):

        result = extract_pdf(self.file_path)

        self.assertIn(
            "Introduction to Programming",
            result["pages"][0]["raw_text"],
        )

    def test_blank_page_is_preserved(self):

        result = extract_pdf(self.file_path)

        page = result["pages"][1]

        self.assertEqual(
            page["raw_text"].strip(),
            "",
        )

        self.assertEqual(
            page["physical_page_number"],
            2,
        )

    def test_layout_information_is_preserved(self):

        result = extract_pdf(self.file_path)

        blocks = result["pages"][0][
            "layout_data"
        ]["blocks"]

        span = blocks[0]["lines"][0]["spans"][0]

        self.assertEqual(
            span["font_size"],
            18,
        )

        self.assertEqual(
            len(span["bbox"]),
            4,
        )

    def test_bookmarks_are_extracted(self):

        result = extract_pdf(self.file_path)

        self.assertEqual(
            len(result["bookmarks"]),
            2,
        )

        self.assertEqual(
            result["bookmarks"][1][
                "physical_page_number"
            ],
            3,
        )

    def test_original_pdf_is_not_modified(self):

        original_data = self.file_path.read_bytes()

        extract_pdf(self.file_path)

        self.assertEqual(
            self.file_path.read_bytes(),
            original_data,
        )
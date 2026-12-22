<<<<<<< HEAD
=======
import hashlib
>>>>>>> agents/1-add-back-button-on-almost-every-screen
import zlib

from pathlib import Path
from zipfile import ZipFile, BadZipFile

from django.core.exceptions import ValidationError

from apps.courses.models import Document

<<<<<<< HEAD
from .ppt_extractor import extract_ppt_text
from .pptx_extractor import extract_pptx_text
from .validator import calculate_file_hash
=======
from .pptx_extractor import extract_pptx_text
>>>>>>> agents/1-add-back-button-on-almost-every-screen


MAX_FILE_SIZE = 25 * 1024 * 1024

MAX_EXPANDED_SIZE = 200 * 1024 * 1024

MAX_ARCHIVE_ENTRIES = 5000


<<<<<<< HEAD
def validate_archive(file):
    file.seek(0)
    try:
        with ZipFile(file) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_ARCHIVE_ENTRIES:
                raise ValidationError("The presentation contains too many internal files.")
            if not {"[Content_Types].xml", "ppt/presentation.xml"}.issubset(archive.namelist()):
                raise ValidationError("Invalid PowerPoint presentation.")
            if any(item.flag_bits & 1 for item in entries):
                raise ValidationError("Encrypted presentations are not supported.")
            if sum(item.file_size for item in entries) > MAX_EXPANDED_SIZE:
                raise ValidationError("The expanded presentation is too large.")
            if archive.testzip() is not None:
                raise ValidationError("The PowerPoint file is corrupted.")
    except (BadZipFile, RuntimeError, NotImplementedError, OSError, zlib.error) as error:
        raise ValidationError("The PowerPoint file is invalid or corrupted.") from error


def validate_pptx(file, course=None):
    try:
        if file.size == 0:
            raise ValidationError("The uploaded file is empty.")
        extension = Path(file.name).suffix.lower()
        if extension not in (".ppt", ".pptx"):
            raise ValidationError("Only PPT and PPTX files are allowed.")
        if file.size > MAX_FILE_SIZE:
            raise ValidationError("File size must not exceed 25 MB.")

        file_hash = calculate_file_hash(file)
        if course is not None and Document.objects.filter(course=course, file_hash=file_hash).exists():
            raise ValidationError("This presentation has already been uploaded to this course.")

        if extension == ".pptx":
            validate_archive(file)
        try:
            slides = extract_ppt_text(file) if extension == ".ppt" else extract_pptx_text(file)
        except Exception as error:
            raise ValidationError(
                "Unable to read the PowerPoint slides. Check for a damaged or password-protected file."
            ) from error

        if not slides:
            raise ValidationError("The presentation contains no slides.")
        if not any(slide["text"].strip() for slide in slides):
            raise ValidationError("No readable text was found in the presentation.")
        return {
            "file_hash": file_hash, "file_size": file.size,
            "total_slides": len(slides), "slides": slides,
        }
    finally:
        file.seek(0)
=======
def calculate_file_hash(file):

    sha256 = hashlib.sha256()

    file.seek(0)

    try:

        for chunk in file.chunks():

            sha256.update(chunk)

        return sha256.hexdigest()

    finally:

        file.seek(0)


def validate_pptx(file, course=None):

    try:

        # Check empty file

        if file.size == 0:

            raise ValidationError(
                "The uploaded file is empty."
            )

        # Check file extension

        extension = Path(file.name).suffix.lower()

        if extension != ".pptx":

            raise ValidationError(
                "Only PPTX files are allowed."
            )

        # Check file size

        if file.size > MAX_FILE_SIZE:

            raise ValidationError(
                "File size must not exceed 25 MB."
            )

        # Calculate SHA-256 hash

        file_hash = calculate_file_hash(file)

        # Check duplicate file within the course

        if course is not None:

            duplicate_exists = Document.objects.filter(
                course_id=course.pk,
                file_hash=file_hash
            ).exists()

            if duplicate_exists:

                raise ValidationError(
                    "This presentation has already "
                    "been uploaded to this course."
                )

        # Validate PowerPoint internal structure

        file.seek(0)

        try:

            with ZipFile(file) as archive:

                entries = archive.infolist()

                if len(entries) > MAX_ARCHIVE_ENTRIES:

                    raise ValidationError(
                        "The presentation contains "
                        "too many internal files."
                    )

                required_files = {
                    "[Content_Types].xml",
                    "ppt/presentation.xml"
                }

                if not required_files.issubset(
                    archive.namelist()
                ):

                    raise ValidationError(
                        "Invalid PowerPoint presentation."
                    )

                if any(
                    item.flag_bits & 1
                    for item in entries
                ):

                    raise ValidationError(
                        "Encrypted presentations "
                        "are not supported."
                    )

                expanded_size = sum(
                    item.file_size
                    for item in entries
                )

                if expanded_size > MAX_EXPANDED_SIZE:

                    raise ValidationError(
                        "The expanded presentation "
                        "is too large."
                    )

                if archive.testzip() is not None:

                    raise ValidationError(
                        "The PowerPoint file is corrupted."
                    )

        except (
            BadZipFile,
            RuntimeError,
            NotImplementedError,
            OSError,
            zlib.error
        ) as error:

            raise ValidationError(
                "The PowerPoint file is invalid "
                "or corrupted."
            ) from error

        # Extract slide text

        file.seek(0)

        try:

            slides = extract_pptx_text(file)

        except Exception as error:

            raise ValidationError(
                "Unable to read the PowerPoint slides."
            ) from error

        # Check number of slides

        if not slides:

            raise ValidationError(
                "The presentation contains no slides."
            )

        # Check readable text

        if not any(
            slide["text"].strip()
            for slide in slides
        ):

            raise ValidationError(
                "No readable text was found "
                "in the presentation."
            )

        # Return validated information

        return {

            "file_hash": file_hash,

            "file_size": file.size,

            "total_slides": len(slides),

            "slides": slides

        }

    finally:

        file.seek(0)
>>>>>>> agents/1-add-back-button-on-almost-every-screen

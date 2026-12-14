import pymupdf


EXTRACTION_VERSION = "1.0.0"


def extract_span(span):

    flags = span.get("flags", 0)

    return {
        "text": span.get("text", ""),
        "font": span.get("font", ""),
        "font_size": span.get("size", 0),
        "flags": flags,
        "color": span.get("color", 0),
        "bbox": list(span["bbox"]),
        "is_bold": bool(
            flags & pymupdf.TEXT_FONT_BOLD
        ),
        "is_italic": bool(
            flags & pymupdf.TEXT_FONT_ITALIC
        ),
        "is_monospaced": bool(
            flags & pymupdf.TEXT_FONT_MONOSPACED
        ),
    }


def extract_line(line):

    spans = [
        extract_span(span)
        for span in line.get("spans", [])
    ]

    return {
        "text": "".join(
            span["text"] for span in spans
        ),
        "bbox": list(line["bbox"]),
        "direction": list(
            line.get("dir", (1, 0))
        ),
        "spans": spans,
    }


def extract_block(block, block_id):

    lines = [
        extract_line(line)
        for line in block.get("lines", [])
    ]

    return {
        "block_id": block_id,
        "bbox": list(block["bbox"]),
        "text": "\n".join(
            line["text"] for line in lines
        ),
        "lines": lines,
    }


def extract_page(page):

    flags = (
        pymupdf.TEXTFLAGS_DICT
        & ~pymupdf.TEXT_PRESERVE_IMAGES
    )

    layout = page.get_text(
        "dict",
        flags=flags,
        sort=True,
    )

    blocks = []

    for block in layout.get("blocks", []):

        if block.get("type") != 0:
            continue

        blocks.append(
            extract_block(
                block,
                block_id=len(blocks),
            )
        )

    raw_text = "\n\n".join(
        block["text"] for block in blocks
    )

    images = [
        {
            "bbox": list(image["bbox"]),
            "width": image["width"],
            "height": image["height"],
        }
        for image in page.get_image_info()
    ]

    warnings = []

    if not raw_text.strip():

        warnings.append(
            "No extractable text found."
        )

    if page.rotation:

        warnings.append(
            "Page contains rotation metadata."
        )

    return {
        "physical_page_number": page.number + 1,
        "printed_page_number": None,
        "raw_text": raw_text,
        "cleaned_text": "",
        "extraction_method": "pymupdf",
        "extraction_warnings": warnings,
        "page_width": float(layout["width"]),
        "page_height": float(layout["height"]),
        "layout_data": {
            "schema_version": EXTRACTION_VERSION,
            "coordinate_space": "pymupdf_unrotated",
            "rotation": page.rotation,
            "width": float(layout["width"]),
            "height": float(layout["height"]),
            "blocks": blocks,
            "images": images,
            "statistics": {
                "character_count": len(raw_text),
                "word_count": len(raw_text.split()),
                "block_count": len(blocks),
                "image_count": len(images),
            },
        },
    }


def extract_pdf(file_path):

    with pymupdf.open(str(file_path)) as pdf:

        if not pdf.is_pdf:

            raise ValueError(
                "The supplied document is not a PDF."
            )

        if pdf.needs_pass or pdf.is_encrypted:

            raise ValueError(
                "Encrypted PDFs are not supported."
            )

        pages = [
            extract_page(page)
            for page in pdf
        ]

        bookmarks = [
            {
                "level": entry[0],
                "title": entry[1],
                "physical_page_number": (
                    entry[2] if entry[2] > 0 else None
                ),
            }
            for entry in pdf.get_toc(simple=True)
        ]

        return {
            "extraction_version": EXTRACTION_VERSION,
            "total_pages": pdf.page_count,
            "bookmarks": bookmarks,
            "pages": pages,
        }
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE


def extract_shape_text(shape):
    texts = []

    if shape.shape_type == MSO_SHAPE_TYPE.GROUP:

        for child_shape in shape.shapes:
            texts.extend(
                extract_shape_text(child_shape)
            )

    elif shape.has_table:

        for row in shape.table.rows:
            for cell in row.cells:

                if cell.text.strip():
                    texts.append(cell.text.strip())

    elif shape.has_text_frame:

        if shape.text.strip():
            texts.append(shape.text.strip())

    return texts


def extract_pptx_text(file):

    file.seek(0)

    try:
        presentation = Presentation(file)

        extracted_slides = []

        for slide_number, slide in enumerate(
            presentation.slides, start=1
        ):

            slide_content = []

            for shape in slide.shapes:

                slide_content.extend(
                    extract_shape_text(shape)
                )

            extracted_slides.append({
                "slide_number": slide_number,
                "text": "\n".join(slide_content)
            })

        return extracted_slides

    finally:
        file.seek(0)
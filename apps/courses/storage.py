from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.core.files.storage import FileSystemStorage


class PrivateDocumentStorage(FileSystemStorage):
    def __init__(self, location=None, base_url=None, **kwargs):
        super().__init__(
            location=location or settings.PRIVATE_DOCUMENT_ROOT,
            base_url=base_url,
            **kwargs,
        )

    @property
    def location(self):
        return str(settings.PRIVATE_DOCUMENT_ROOT)

    def url(self, name):
        raise ValueError("Private academic documents are not served by URL.")


def document_upload_path(instance, filename):
    folder = "handouts" if instance.kind == "HANDOUT" else "past_papers"
    return str(Path(folder) / f"{uuid4()}.pdf")

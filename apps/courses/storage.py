
from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.utils.deconstruct import deconstructible


@deconstructible
class PrivateDocumentStorage(FileSystemStorage):

    def __init__(self):

        super().__init__(
            location=settings.PRIVATE_MEDIA_ROOT
        )

    def url(self, name):

        raise ValueError(
            "Private documents do not have public URLs."
        )


private_document_storage = PrivateDocumentStorage()

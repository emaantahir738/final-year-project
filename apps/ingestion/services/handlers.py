from .extract import extract_handout
from ..models import Job

HANDLERS = {Job.Kind.EXTRACT_HANDOUT: extract_handout}

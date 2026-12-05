from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_GET

from apps.accounts.decorators import teacher_required

from .models import Job


@teacher_required
@require_GET
def job_detail(request, job_id):
    job = get_object_or_404(Job, pk=job_id)
    return render(request, "ingestion/job_detail.html", {"job": job})

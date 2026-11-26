from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import redirect

from ..permissions import home_for


@login_required
def home(request):
    return redirect(home_for(request.user))


def healthz(request):
    return JsonResponse({"status": "ok"})

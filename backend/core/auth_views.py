import json
from json import JSONDecodeError

from django.contrib.auth import authenticate, login, logout
from django.http import JsonResponse
from django.middleware.csrf import get_token, rotate_token
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from core.models import UserProfile


def serialize_user(user):
    profile, _ = UserProfile.objects.get_or_create(user=user)
    return {
        "username": user.get_username(),
        "name": profile.name,
        "role": profile.effective_role,
        "brands": profile.brands if profile.effective_role != UserProfile.Role.ADMIN else [],
        "queue_ids": [str(queue_id) for queue_id in profile.queues.values_list("id", flat=True)],
        "queue_names": list(profile.queues.values_list("name", flat=True)),
    }


@ensure_csrf_cookie
@require_GET
def csrf_cookie(request):
    return JsonResponse({"csrfToken": get_token(request)})


@require_GET
def current_user(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Autenticação necessária."}, status=401)
    return JsonResponse({"user": serialize_user(request.user)})


@require_POST
def login_view(request):
    try:
        data = json.loads(request.body or b"{}")
    except (JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"error": "O corpo deve ser JSON válido."}, status=400)
    if not isinstance(data, dict):
        return JsonResponse({"error": "O corpo deve ser um objeto JSON."}, status=400)
    username = data.get("username")
    password = data.get("password")
    if not isinstance(username, str) or not isinstance(password, str) or not username or not password:
        return JsonResponse({"error": "Informe usuário e senha."}, status=400)
    user = authenticate(request, username=username, password=password)
    if user is None or not user.is_active:
        return JsonResponse({"error": "Usuário ou senha inválidos."}, status=401)
    login(request, user)
    rotate_token(request)
    return JsonResponse({"user": serialize_user(user), "csrfToken": get_token(request)})


@require_POST
def logout_view(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Autenticação necessária."}, status=401)
    logout(request)
    return JsonResponse({"ok": True})

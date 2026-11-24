from django.http import JsonResponse


class ApiAuthenticationMiddleware:
    """Require a valid Django session on every operational API endpoint."""

    PUBLIC_PATHS = {"/api/health", "/api/auth/csrf", "/api/auth/login"}
    # Rotas autenticadas por token próprio na view (canais e atendente de IA via broker).
    TOKEN_PREFIXES = ("/api/channels/", "/api/agent/")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith(self.TOKEN_PREFIXES):
            return self.get_response(request)
        if request.path.startswith("/api/") and request.path not in self.PUBLIC_PATHS:
            if not request.user.is_authenticated:
                return JsonResponse({"error": "Autenticação necessária."}, status=401)
        return self.get_response(request)

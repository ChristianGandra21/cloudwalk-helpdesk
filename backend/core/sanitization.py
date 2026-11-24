"""Best-effort deterministic redaction for sensitive text before storage or sharing."""

import re


_CREDENTIAL_VALUE = re.compile(
    r"(?i)\b(senha|password|passphrase|passcode|pin)\b\s*(?:é|is|:|=)\s*(?:\"([^\"]{1,200})\"|'([^']{1,200})'|([^\s,;.!?]{1,200}))"
)
_AUTH_CODE_VALUE = re.compile(
    r"(?i)\b(c[oó]digo(?:\s+de)?\s+(?:verifica[cç][aã]o|autentica[cç][aã]o|seguran[cç]a)|otp|2fa)\b\s*(?:é|is|:|=)\s*([A-Z0-9-]{4,12})"
)
_BEARER = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}")
_TOKEN = re.compile(
    r"\b(?:gsk_[A-Za-z0-9_-]{10,}|sk-[A-Za-z0-9_-]{10,}|gh[pousr]_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9-]{10,})\b"
)
_EMAIL = re.compile(r"(?i)\b[A-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Z0-9-]+(?:\.[A-Z0-9-]+)+\b")
_NUMBER_SEQUENCE = re.compile(r"(?<!\d)(?:\d[ .-]?){12,18}\d(?!\d)")
_CPF = re.compile(r"(?<!\d)(?:\d{3}\.\d{3}\.\d{3}-\d{2}|\d{11})(?!\d)")
_CNPJ = re.compile(r"(?<!\d)(?:\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}|\d{14})(?!\d)")
_LABELED_PHONE = re.compile(
    r"(?i)\b(telefone|celular|fone|phone|whatsapp)\b\s*(?:é|e|:|=)\s*(\+?[\d() .-]{8,22}\d)"
)
_BR_PHONE = re.compile(r"(?<!\w)(?:\+?55\s*)?(?:\(?\d{2}\)?\s*)?9?\d{4}[ .-]?\d{4}(?!\w)")


def _digits(value):
    return re.sub(r"\D", "", value)


def _valid_cpf(value):
    digits = _digits(value)
    if len(digits) != 11 or len(set(digits)) == 1:
        return False
    first = sum(int(digits[i]) * (10 - i) for i in range(9))
    check1 = (first * 10) % 11 % 10
    second = sum(int(digits[i]) * (11 - i) for i in range(10))
    check2 = (second * 10) % 11 % 10
    return digits[-2:] == f"{check1}{check2}"


def _valid_cnpj(value):
    digits = _digits(value)
    if len(digits) != 14 or len(set(digits)) == 1:
        return False

    def check_digit(part, weights):
        remainder = sum(int(digit) * weight for digit, weight in zip(part, weights)) % 11
        return "0" if remainder < 2 else str(11 - remainder)

    first = check_digit(digits[:12], [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    second = check_digit(digits[:12] + first, [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    return digits[-2:] == first + second


def _valid_luhn(value):
    digits = _digits(value)
    if not 13 <= len(digits) <= 19 or len(set(digits)) == 1:
        return False
    total = 0
    for index, char in enumerate(reversed(digits)):
        number = int(char)
        if index % 2:
            number *= 2
            if number > 9:
                number -= 9
        total += number
    return total % 10 == 0


def redact_sensitive_data(text):
    """Return redacted text and detected categories; never include matched values."""
    if not isinstance(text, str) or not text:
        return text, []

    categories = set()

    def replace(pattern, category, replacement, *, predicate=None, group=0):
        nonlocal text

        def sub(match):
            target = match.group(group)
            if predicate and not predicate(target):
                return match.group(0)
            categories.add(category)
            if group == 0:
                return replacement
            return match.group(0).replace(target, replacement)

        text = pattern.sub(sub, text)

    replace(_CREDENTIAL_VALUE, "credential", "[CREDENCIAL_REDACTADA]", group=0)
    replace(_AUTH_CODE_VALUE, "authentication_code", "[CODIGO_REDACTADO]", group=0)
    replace(_BEARER, "access_token", "[TOKEN_REDACTADO]")
    replace(_TOKEN, "access_token", "[TOKEN_REDACTADO]")
    replace(_EMAIL, "email", "[EMAIL_REDACTADO]")
    replace(_CNPJ, "cnpj", "[CNPJ_REDACTADO]", predicate=_valid_cnpj)
    replace(_CPF, "cpf", "[CPF_REDACTADO]", predicate=_valid_cpf)
    replace(_NUMBER_SEQUENCE, "payment_card", "[CARTAO_REDACTADO]", predicate=_valid_luhn)
    replace(_LABELED_PHONE, "phone", "[TELEFONE_REDACTADO]", group=2)
    replace(_BR_PHONE, "phone", "[TELEFONE_REDACTADO]")

    return text, sorted(categories)


def redact_structure(value):
    """Redact strings recursively in JSON-like API values."""
    if isinstance(value, str):
        return redact_sensitive_data(value)
    if isinstance(value, list):
        safe_items = []
        categories = set()
        for item in value:
            safe_item, found = redact_structure(item)
            safe_items.append(safe_item)
            categories.update(found)
        return safe_items, sorted(categories)
    if isinstance(value, dict):
        safe_values = {}
        categories = set()
        for key, item in value.items():
            safe_item, found = redact_structure(item)
            safe_values[key] = safe_item
            categories.update(found)
        return safe_values, sorted(categories)
    return value, []

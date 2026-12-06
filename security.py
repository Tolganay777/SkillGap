"""Қауіпсіздік: құпиясөз хэші, құпиясөз ережесі, бір реттік кодтар.

Құпиясөз ашық түрде ешқашан сақталмайды. Жаңа хэштер scrypt арқылы жасалады,
ескі PBKDF2 хэштері де тексеріледі (бұрынғы аккаунттар жұмыс істей береді).
"""
import base64
import hashlib
import hmac
import re
import secrets

MIN_PASSWORD = 8
MAX_FAILED_LOGINS = 5          # қатарынан қате кіру саны
LOCK_MINUTES = 15              # бұғаттау уақыты
CODE_MINUTES = 10              # поштаға жіберілген кодтың жарамдылығы
CODE_ATTEMPTS = 5              # кодты енгізу әрекеті
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[A-Za-z]{2,}$")


def _b64(raw):
    return base64.b64encode(raw).decode()


def hash_password(password):
    salt = secrets.token_bytes(16)
    if hasattr(hashlib, "scrypt"):
        raw = hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
        return f"scrypt$16384$8$1${_b64(salt)}${_b64(raw)}"
    raw = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000)
    return f"pbkdf2_sha256$600000${_b64(salt)}${_b64(raw)}"


def verify_password(password, stored):
    try:
        parts = stored.split("$")
        if parts[0] == "scrypt":
            n, r, p = (int(x) for x in parts[1:4])
            salt, expected = base64.b64decode(parts[4]), base64.b64decode(parts[5])
            raw = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=len(expected))
        else:                                          # pbkdf2_sha256$iter$salt$hash
            salt, expected = base64.b64decode(parts[2]), base64.b64decode(parts[3])
            raw = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, int(parts[1]))
        return hmac.compare_digest(raw, expected)
    except (ValueError, IndexError, TypeError, AttributeError):
        return False


def password_problem(password):
    """Қате мәтінін немесе None қайтарады."""
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        return f"Құпия сөз кемінде {MIN_PASSWORD} таңбадан тұруы керек"
    if len(password) > 200:
        return "Құпия сөз тым ұзын"
    if not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):
        return "Құпия сөзде әріп пен сан болуы керек"
    return None


def valid_email(email):
    return isinstance(email, str) and len(email) <= 254 and bool(EMAIL_RE.match(email))


def new_code():
    """6 таңбалы кездейсоқ код."""
    return f"{secrets.randbelow(10 ** 6):06d}"


def hash_code(code):
    return hashlib.sha256(str(code).encode()).hexdigest()

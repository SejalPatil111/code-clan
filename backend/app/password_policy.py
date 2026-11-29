"""Password policy for self-service password creation / change / reset."""

import re
from typing import Optional

MIN_LENGTH = 8
MAX_LENGTH = 128

# Small built-in deny list of very common passwords (lower-case). Not a substitute for a breach
# corpus check, but stops the worst choices without external dependencies.
COMMON_PASSWORDS = frozenset(
    """
    password password1 password123 passw0rd p@ssw0rd p@ssword 12345678 123456789 1234567890 11111111
    qwerty123 qwertyuiop 1q2w3e4r 1q2w3e4r5t iloveyou admin123 welcome1 welcome123 letmein123
    abc12345 abcd1234 abcdefgh test1234 changeme codeclan codeclan123 student123 teacher123
    football1 monkey123 dragon123 master123 sunshine1 princess1 123123123 987654321 00000000
    """.split()
)


def password_problem(password: str, *, email: Optional[str] = None, name: Optional[str] = None) -> Optional[str]:
    """Return a user-facing reason the password is unacceptable, or None if it is fine."""
    if len(password) < MIN_LENGTH:
        return f"Password must be at least {MIN_LENGTH} characters long."
    if len(password) > MAX_LENGTH:
        return f"Password must be at most {MAX_LENGTH} characters long."
    low = password.lower()
    if low in COMMON_PASSWORDS:
        return "That password is too common. Choose something less guessable."
    if len(set(password)) < 4:
        return "Password is too repetitive."
    if re.fullmatch(r"\d+", password):
        return "Password cannot be only digits."
    if email:
        local = email.split("@")[0].lower()
        if low == email.lower() or (len(local) >= 4 and low == local):
            return "Password must not be the same as your email."
    if name and len(name.strip()) >= 4 and low == name.strip().lower():
        return "Password must not be the same as your name."
    return None

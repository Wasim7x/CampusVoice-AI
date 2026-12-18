"""Helpers that keep personal data out of API responses and logs."""


def mask_email(email: str) -> str:
    """'wasim@example.com' -> 'wa***@example.com'; 'ab@x.com' -> 'a***@x.com'."""
    local, sep, domain = email.partition("@")
    if not sep:
        return "***"
    visible = local[:2] if len(local) > 2 else local[:1]
    return f"{visible}***@{domain}"

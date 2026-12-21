"""Configuration responses (pass 6). They say what is set and where it comes from, never a key
or a token."""

from typing import Literal

from pydantic import BaseModel, Field

Source = Literal["saved", "env"]


class GmailStatusResponse(BaseModel):
    ready: bool = Field(description="Gmail can be used to send: client and refresh token are set.")
    client_configured: bool = Field(description="GMAIL_CLIENT_ID and GMAIL_CLIENT_SECRET are set.")
    connected: bool = Field(description="A refresh token is set (checked with Google on the next email).")
    token_source: Source | None = Field(description="saved = connected through the app; env = GMAIL_REFRESH_TOKEN.")
    account: str | None = Field(description="The connected Gmail address, when known.")
    admin_email: str | None
    admin_email_source: Source | None
    redirect_uri: str = Field(description="Register exactly this address at Google as an authorized redirect URI.")
    problems: list[str]

from typing import Literal
from pydantic import BaseModel, Field, field_validator
from app.config import settings
from app.services.security import sanitize_plain_text


class RewriteRequest(BaseModel):
    text: str = Field(..., min_length=1, description="The sentence or text segment to rewrite.")
    tone: Literal["academic", "standard", "creative"] = Field(
        "academic",
        description="The tone of the rewritten text: 'academic', 'standard', or 'creative'.",
    )

    @field_validator("text")
    @classmethod
    def sanitize_text(cls, v: str) -> str:
        cleaned = sanitize_plain_text(v, max_length=settings.MAX_REWRITE_CHARS)
        if not cleaned:
            raise ValueError("Text cannot be empty.")
        return cleaned


class RewriteResponse(BaseModel):
    original_text: str = Field(..., description="The original text segment before rewriting.")
    rewritten_text: str = Field(..., description="The paraphrased/rewritten text segment.")

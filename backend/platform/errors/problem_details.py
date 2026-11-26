"""RFC 7807 Problem Details response envelope."""
from pydantic import BaseModel, Field
from typing import Optional, Dict, Any


class ProblemDetails(BaseModel):
    """Standardized error envelope complying with RFC 7807."""
    type: str = Field(..., description="URI reference identifying the problem type")
    title: str = Field(..., description="Short, human-readable summary of problem")
    status: int = Field(..., description="HTTP status code")
    detail: str = Field(..., description="Human-readable explanation specific to this occurrence")
    code: str = Field(..., description="Machine-readable application error code")
    correlation_id: str = Field(default="unknown", description="Unique request tracing correlation identifier")
    invalid_params: Optional[Dict[str, Any]] = Field(default=None, description="Optional parameter validation details")

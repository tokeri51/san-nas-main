"""
A generic return class to be used by all functions in the application
to standardize the return values and provide a consistent structure for 
handling success, error messages, and data.
Attributes:
result  : an integer value. 0 indicates success, non-zero value indicates error.
message : a string that provides additional information about the result,
          such as error messages or success confirmations.
data    : an object that can hold any additional data related to the result.
"""
from pydantic import BaseModel, Field, ConfigDict
from typing import Optional
from enum import Enum

class ErrorCodes(int, Enum):
    SUCCESS = 0
    FILE_NOT_FOUND = -1
    FILE_READ = -2
    FILE_WRITE = -3
    INVALID_LICENSE = -4
    LICENSE_EXPIRED = -5
    LICENSE_NEARLY_EXPIRED = -6


class ReturnValue(BaseModel):
    result: int = Field(..., description="0 for success, non-zero for error")
    message: str = Field(..., description="Additional information about the result")
    data: Optional[object] = Field(None, description="Additional data related to the result")
        
    model_config = ConfigDict(extra='forbid')  # Forbid extra fields not defined in the model

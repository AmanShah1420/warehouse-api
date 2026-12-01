"""Single error envelope: {"code": str, "message": str, "fields": {name: [msgs]}}."""
from rest_framework import status
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.views import exception_handler as drf_exception_handler


class Conflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The request conflicts with the current state. Refresh and try again."
    default_code = "conflict"

    def __init__(self, detail=None, fields=None):
        super().__init__(detail)
        self.fields = fields or {}


class WarehouseBusy(APIException):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_detail = "The warehouse is busy with another operation. Please retry shortly."
    default_code = "warehouse_busy"
    wait = 1  # DRF includes Retry-After in the response.


def _flatten(detail):
    if isinstance(detail, dict):
        return {k: _flatten(v) for k, v in detail.items()}
    if isinstance(detail, (list, tuple)):
        return [str(d) if not isinstance(d, (dict, list)) else _flatten(d) for d in detail]
    return [str(detail)]


def exception_handler(exc, context):
    response = drf_exception_handler(exc, context)
    if response is None:
        return None
    if isinstance(exc, ValidationError):
        fields, message = {}, "Please correct the highlighted fields."
        flat = _flatten(exc.detail)
        if isinstance(flat, dict):
            non_field = flat.pop("non_field_errors", None)
            fields = flat
            if non_field:
                message = " ".join(non_field)
            elif len(fields) == 1 and "detail" in fields:
                message, fields = fields.pop("detail")[0], {}
        else:
            message = " ".join(flat)
        response.data = {"code": "validation_error", "message": message, "fields": fields}
    else:
        code = getattr(exc, "default_code", "error")
        if hasattr(exc, "detail") and hasattr(exc.detail, "code"):
            code = exc.detail.code
        message = str(exc.detail) if hasattr(exc, "detail") else "Request failed."
        response.data = {"code": str(code), "message": message, "fields": getattr(exc, "fields", {})}
    return response

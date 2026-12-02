"""Domain errors. Each carries the HTTP status the API should return."""


class PivaanError(Exception):
    status = 400


class NotFound(PivaanError):
    status = 404


class Conflict(PivaanError):
    status = 409


class InvalidTransition(PivaanError):
    status = 409


class Forbidden(PivaanError):
    status = 403

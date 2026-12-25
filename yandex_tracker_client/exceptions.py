# -*- coding: utf-8 -*-

import traceback
import six


class TrackerError(Exception):
    """Base class for all Tracker client errors."""


class TrackerClientError(TrackerError):
    """Base class for exceptions on client side."""


@six.python_2_unicode_compatible
class UnencodableValue(TrackerClientError, ValueError):
    """Failure to put a value into a json-envelope."""

    value = None

    def __init__(self, value):
        self.value = value
        super(UnencodableValue, self).__init__(value)

    def __str__(self):
        return "Unable to json-encode value {value!r} of type {type!r}".format(
            value=self.value,
            type=type(self.value),
        )


@six.python_2_unicode_compatible
class InvalidAttachmentName(TrackerClientError, ValueError):
    """Attachment name is not a plain file name."""

    name = None

    def __init__(self, name):
        self.name = name
        super(InvalidAttachmentName, self).__init__(name)

    def __str__(self):
        return "Attachment name {name!r} is not a plain file name".format(
            name=self.name,
        )


@six.python_2_unicode_compatible
class TrackerRequestError(TrackerError, IOError):
    """Connection failure below HTTP layer."""

    original_error = None

    def __init__(self, original_error):
        self.original_error = original_error
        super(TrackerRequestError, self).__init__(original_error)

    def __str__(self):
        lines = ["Failed to communicate with server:"]
        lines.extend(
            line.rstrip('\n')
            for line in traceback.format_exception_only(
                type(self.original_error),
                self.original_error,
            )
        )
        return "\n".join(lines)


@six.python_2_unicode_compatible
class TrackerServerError(TrackerError, IOError):
    """Base class for error conditions on server side."""

    response = None
    status_code = None
    reason = None
    errors = None
    error_messages = None
    errors_data = None

    def __init__(self, response):
        self.response = response
        self.status_code = response.status_code
        self.reason = response.reason
        try:
            error = response.json()
        except Exception:
            pass
        else:
            self.errors = error.get('errors')
            self.error_messages = error.get('errorMessages')
            self.errors_data = error.get('errorsData')
        super(TrackerServerError, self).__init__(response)

    def __str__(self):
        lines = []
        if self.__class__ is TrackerServerError:
            # Include informational header for unrecognized exceptions
            # In presence a subclass name, it is superfluous.
            lines.append("({}) {}".format(self.status_code, self.reason))
        if self.errors:
            lines.extend(
                u"- {}: {}".format(key, message)
                for key, message in sorted(self.errors.items())
            )
        if self.error_messages:
            lines.extend(self.error_messages)
        return "\n".join(lines)


class OutOfRetries(TrackerServerError):

    def __str__(self):
        return "\n".join((
            "Out of retries, last error was:",
            super(OutOfRetries, self).__str__()
        ))


class InvalidJSONResponse(TrackerServerError, ValueError):
    """Failed to parse JSON from response."""

    def __str__(self):
        return "\n".join((
            "Unable to json-decode response.",
            super(InvalidJSONResponse, self).__str__()
        ))


class BadRequest(TrackerServerError):
    pass


class Unauthorized(TrackerServerError):
    pass


class Forbidden(TrackerServerError):
    pass


class NotFound(TrackerServerError):
    pass


class Conflict(TrackerServerError):
    pass


class PreconditionFailed(TrackerServerError):
    pass


class UnprocessableEntity(TrackerServerError):
    pass


class Locked(TrackerServerError):
    pass


class PreconditionRequired(TrackerServerError):
    pass


class TooManyRequests(TrackerServerError):
    pass


STATUS_CODES = {
    400: BadRequest,
    401: Unauthorized,
    403: Forbidden,
    404: NotFound,
    409: Conflict,
    412: PreconditionFailed,
    422: UnprocessableEntity,
    423: Locked,
    428: PreconditionRequired,
    429: TooManyRequests,
}

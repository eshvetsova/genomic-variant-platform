class DomainError(Exception):
    """Base class for expected application errors."""


class NotFoundError(DomainError):
    """The requested application resource does not exist."""


class ConflictError(DomainError):
    """The request conflicts with existing application state."""


class InvalidInputError(DomainError):
    """The request contains invalid input."""


class PayloadTooLargeError(InvalidInputError):
    """The uploaded request or file exceeds the configured size limit."""


class ProjectNotFoundError(NotFoundError):
    def __init__(self, project_id):
        super().__init__(f"Project {project_id} was not found")


class ProjectNameAlreadyExistsError(ConflictError):
    def __init__(self, name: str):
        super().__init__(f"A project named {name!r} already exists")

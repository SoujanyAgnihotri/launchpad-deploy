class DeployError(Exception):
    """A problem worth showing on the button, with the HTTP status to send.

    fix_url is a page that solves it, such as GitHub's "new file" form.
    """

    def __init__(self, message: str, status: int = 422, fix_url: str | None = None):
        super().__init__(message)
        self.status = status
        self.fix_url = fix_url

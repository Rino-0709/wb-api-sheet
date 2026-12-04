class PresentationError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message

    def body(self):
        return {"error": {"code": self.code, "message": self.message}}


def invalid_document():
    return PresentationError(422, "invalid_document", "The presentation document is invalid.")

from school_lab.errors import SubmissionError
from school_lab.hashing import submission_hash
from school_lab.models import Acceptance, Submission
from school_lab.repositories import SubmissionRepository


class SubmissionService:
    def __init__(self, repository: SubmissionRepository) -> None:
        self.repository = repository

    def accept(self, submission: Submission) -> Acceptance:
        digest = submission_hash(submission)
        previous = self.repository.add_if_absent(submission)
        if previous is None:
            return Acceptance("accepted", submission, digest)
        if submission_hash(previous) != digest:
            raise SubmissionError(
                "conflict", "submission_id", "Для новой версии требуется новый ID"
            )
        return Acceptance("duplicate", previous, digest)

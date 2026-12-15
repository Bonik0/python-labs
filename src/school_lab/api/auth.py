from dataclasses import dataclass
from typing import Annotated, Literal

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from school_lab.models import Submission


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: str
    role: Literal["student", "teacher"]
    assignment_ids: tuple[str, ...] = ()

    def can_read(self, submission: Submission) -> bool:
        if self.role == "student":
            return submission.student_id == self.user_id
        return submission.assignment_id in self.assignment_ids


async def authenticate(
    request: Request,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))
    ],
) -> Principal:
    user = (
        request.app.state.tokens.get(credentials.credentials) if credentials else None
    )
    if not user:
        raise HTTPException(401, headers={"WWW-Authenticate": "Bearer"})
    return user


User = Annotated[Principal, Depends(authenticate)]

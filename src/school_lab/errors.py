class SubmissionError(Exception):
    def __init__(self, code: str, field: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.field = field
        self.message = message

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "field": self.field, "message": self.message}


class InvalidDecisionError(ValueError):
    """Решение преподавателя нарушает правила ручного разбора."""


class AnalysisFailure(Exception):
    """Анализ завершился ошибкой или нарушил контракт."""


class InvalidSourceError(AnalysisFailure):
    """Из исходного кода проверяемой сдачи нельзя извлечь признаки."""


class QueueFullError(Exception):
    """В очереди нет места для нового задания."""


class JobNotFoundError(Exception):
    """Задание с указанным ID не найдено."""


class ExecutorClosedError(Exception):
    """Исполнитель не принимает новые задания."""


class IdempotencyConflict(Exception):
    """Ключ уже использован для другого запроса."""


class InvalidJobTransition(ValueError):
    """Операция несовместима с состоянием задания или номером попытки."""

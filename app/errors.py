"""Ошибки операций. Способ их отображения выбирает вызывающий код."""


class NotFound(Exception):
    """Запись отсутствует или недоступна пользователю."""


class AccessDenied(Exception):
    """Действие недоступно для этой роли."""


class Conflict(Exception):
    """Состояние заявки не позволяет выполнить операцию."""


class InvalidInput(ValueError):
    def __init__(self, errors: dict[str, str]):
        self.errors = errors
        super().__init__(errors)

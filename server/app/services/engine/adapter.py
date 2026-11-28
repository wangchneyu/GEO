from abc import ABC, abstractmethod

from ...schemas import EngineRequest, EngineResult


class EngineError(Exception):
    """契约 04 §5：可映射为内部 HTTP 错误与 job 失败样本。"""

    def __init__(self, code: str, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


class EngineAdapter(ABC):
    engine_id: str

    @abstractmethod
    def generate(self, request: EngineRequest) -> EngineResult:
        raise NotImplementedError
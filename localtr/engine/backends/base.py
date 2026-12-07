"""Backend interface shared by the llama.cpp engine and the test double."""
from __future__ import annotations

import abc
from dataclasses import dataclass


class BackendError(RuntimeError):
    pass


class ModelNotLoaded(BackendError):
    pass


@dataclass
class GenerationParams:
    temperature: float = 0.1
    top_p: float = 0.9
    top_k: int = 40
    repeat_penalty: float = 1.02
    max_tokens: int = 1024
    stop: tuple[str, ...] = ()
    seed: int | None = None


class Backend(abc.ABC):
    """A loaded language model that turns chat messages into text."""

    name = "base"

    @abc.abstractmethod
    def load(self, **kwargs) -> None: ...

    @abc.abstractmethod
    def unload(self) -> None: ...

    @property
    @abc.abstractmethod
    def is_loaded(self) -> bool: ...

    @abc.abstractmethod
    def complete(self, messages: list[dict], params: GenerationParams) -> str: ...

    def info(self) -> dict:
        return {"backend": self.name, "loaded": self.is_loaded}

    def count_tokens(self, text: str) -> int:
        """Exact count when the backend has a tokenizer, estimate otherwise."""
        from ..chunker import estimate_tokens

        return estimate_tokens(text)

    @property
    def context_size(self) -> int:
        return 8192

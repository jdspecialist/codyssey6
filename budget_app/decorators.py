from __future__ import annotations

from collections.abc import Callable
from functools import wraps
import logging
import sys
import time
from typing import ParamSpec, TypeVar

from .models import AppError, StorageError

P = ParamSpec("P")
R = TypeVar("R")

LOGGER_NAME = "budget_app"


def get_logger(verbose: bool = False) -> logging.Logger:
    """stderr 기반 로거를 반환 (stdout 출력 오염 방지)."""
    logger = logging.getLogger(LOGGER_NAME)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stderr)
        formatter = logging.Formatter("[%(levelname)s] %(message)s")
        handler.setFormatter(formatter)
        logger.addHandler(handler)
        logger.propagate = False

    logger.setLevel(logging.DEBUG if verbose else logging.WARNING)
    return logger


def log_execution(label: str | None = None) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """함수 시작/종료를 stderr 로그로 남기는 데코레이터."""

    def decorator(func: Callable[P, R]) -> Callable[P, R]:
        op_name = label or func.__qualname__

        @wraps(func)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            logger = logging.getLogger(LOGGER_NAME)
            logger.debug("실행 시작: %s", op_name)
            try:
                result = func(*args, **kwargs)
            except Exception:
                logger.debug("실행 실패: %s", op_name)
                raise
            logger.debug("실행 완료: %s", op_name)
            return result

        return wrapper

    return decorator


def measure_time(
    label: str | None = None,
    *,
    threshold_ms: float = 0.0,
) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """실행 시간을 측정해 임계값 이상일 때 stderr 로그로 기록하는 데코레이터."""

    def decorator(func: Callable[P, R]) -> Callable[P, R]:
        op_name = label or func.__qualname__

        @wraps(func)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            start = time.perf_counter()
            try:
                return func(*args, **kwargs)
            finally:
                elapsed_ms = (time.perf_counter() - start) * 1000.0
                if elapsed_ms >= threshold_ms:
                    logger = logging.getLogger(LOGGER_NAME)
                    logger.debug("소요 시간 (%s): %.2f ms", op_name, elapsed_ms)

        return wrapper

    return decorator


def handle_errors(
    error_stream: object = None,
) -> Callable[[Callable[P, int]], Callable[P, int]]:
    """CLI 진입/핸들러용 예외 처리 데코레이터.

    스택트레이스를 출력하지 않고 [오류]와 [힌트]를 출력한 뒤 종료 코드를 반환한다.
    """
    stream = error_stream if error_stream is not None else sys.stderr

    def decorator(func: Callable[P, int]) -> Callable[P, int]:
        @wraps(func)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> int:
            try:
                return func(*args, **kwargs)
            except AppError as exc:
                print(f"[오류] {exc.message}", file=stream)  # type: ignore[arg-type]
                if exc.hint:
                    print(f"[힌트] {exc.hint}", file=stream)  # type: ignore[arg-type]
                return exc.exit_code
            except KeyboardInterrupt:
                print("\n[오류] 사용자에 의해 입력이 취소되었습니다.", file=stream)  # type: ignore[arg-type]
                print("[힌트] 필요한 명령을 다시 실행하세요.", file=stream)  # type: ignore[arg-type]
                return 130
            except OSError as exc:
                wrapped = StorageError(
                    f"파일 시스템 처리 중 오류가 발생했습니다: {exc.strerror or exc}",
                    hint="저장 폴더 권한과 디스크 공간, 경로(-data-dir)를 확인하세요.",
                )
                print(f"[오류] {wrapped.message}", file=stream)  # type: ignore[arg-type]
                print(f"[힌트] {wrapped.hint}", file=stream)  # type: ignore[arg-type]
                return wrapped.exit_code
            except Exception as exc:
                print(f"[오류] 알 수 없는 오류가 발생했습니다: {exc}", file=stream)  # type: ignore[arg-type]
                print("[힌트] 입력값과 저장 파일 형식을 점검한 뒤 다시 시도하세요.", file=stream)  # type: ignore[arg-type]
                return 1

        return wrapper

    return decorator
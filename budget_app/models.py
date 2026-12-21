from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
import re
from typing import Any, Literal

TxType = Literal["income", "expense"]

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
_TX_ID_RE = re.compile(r"^TX-(\d+)$")


class AppError(Exception):
    """스택트레이스 대신 사용자 메시지와 해결 힌트를 전달하는 기반 예외."""

    def __init__(self, message: str, hint: str = "", exit_code: int = 1) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.exit_code = exit_code


class ValidationError(AppError):
    """입력값/스키마 검증 실패."""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message, hint=hint, exit_code=2)


class NotFoundError(AppError):
    """대상 ID나 리소스가 존재하지 않을 때."""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message, hint=hint, exit_code=3)


class ConflictError(AppError):
    """사용 중인 카테고리 삭제 등 충돌 상황."""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message, hint=hint, exit_code=4)


class StorageError(AppError):
    """파일 입출력, 파싱, 원자적 교체 실패."""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message, hint=hint, exit_code=5)


def parse_date_str(value: str) -> date:
    """YYYY-MM-DD 문자열을 검증하고 date 객체로 반환."""
    text = value.strip()
    if not _DATE_RE.match(text):
        raise ValidationError(
            "날짜 형식이 올바르지 않습니다 (YYYY-MM-DD).",
            hint="예: 2024-01-15",
        )
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValidationError(
            f"존재하지 않는 날짜입니다: {text}",
            hint="유효한 달력 날짜(예: 2024-01-15)를 입력하세요.",
        ) from exc


def validate_month_str(value: str) -> str:
    """YYYY-MM 문자열을 검증하고 정규화해 반환."""
    text = value.strip()
    if not _MONTH_RE.match(text):
        raise ValidationError(
            "월 형식이 올바르지 않습니다 (YYYY-MM).",
            hint="예: 2024-01",
        )
    try:
        datetime.strptime(f"{text}-01", "%Y-%m-%d")
    except ValueError as exc:
        raise ValidationError(
            f"존재하지 않는 연월입니다: {text}",
            hint="월은 01~12 사이여야 합니다 (예: 2024-01).",
        ) from exc
    return text


def validate_tx_type(value: str) -> TxType:
    """거래 타입(income/expense) 검증."""
    normalized = value.strip().lower()
    if normalized not in ("income", "expense"):
        raise ValidationError(
            f"허용되지 않은 거래 타입입니다: {value}",
            hint="'income' 또는 'expense' 중 하나를 입력하세요.",
        )
    return normalized  # type: ignore[return-value]


def validate_amount(value: int | str) -> int:
    """양수 정수 금액 검증."""
    if isinstance(value, bool):
        raise ValidationError(
            "금액은 양수 정수여야 합니다.",
            hint="예: 15000",
        )
    try:
        amount = int(str(value).strip())
    except ValueError as exc:
        raise ValidationError(
            f"금액을 정수로 변환할 수 없습니다: {value}",
            hint="숫자만 입력하세요 (예: 15000).",
        ) from exc

    if amount <= 0:
        raise ValidationError(
            "금액은 0보다 큰 양수여야 합니다.",
            hint="1 이상의 정수를 입력하세요.",
        )
    return amount


def normalize_category(value: str) -> str:
    """카테고리명 공백 정리 및 검증."""
    category = value.strip()
    if not category:
        raise ValidationError(
            "카테고리가 비어 있습니다.",
            hint="등록된 카테고리명을 입력하세요 (예: food).",
        )
    return category


def parse_tags(value: str | list[str] | None) -> list[str]:
    """쉼표 구분 문자열 또는 리스트를 중복 제거된 태그 리스트로 변환."""
    if value is None:
        return []
    raw_items = value.split(",") if isinstance(value, str) else value
    tags: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        tag = item.strip()
        if tag and tag not in seen:
            seen.add(tag)
            tags.append(tag)
    return tags


def format_tx_id(seq: int) -> str:
    """순번을 TX-000001 형식의 거래 ID로 변환."""
    if seq <= 0:
        raise ValidationError("거래 ID 순번은 1 이상이어야 합니다.")
    return f"TX-{seq:06d}"


def parse_tx_id_seq(tx_id: str) -> int:
    """TX-000001에서 순번을 추출. 형식이 다르면 0 반환."""
    match = _TX_ID_RE.match(tx_id.strip())
    return int(match.group(1)) if match else 0


@dataclass(slots=True)
class Transaction:
    """거래 내역 도메인 모델."""

    id: str
    tx_type: TxType
    tx_date: date
    amount: int
    category: str
    memo: str = ""
    tags: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.id.strip():
            raise ValidationError("거래 ID가 비어 있습니다.")
        self.tx_type = validate_tx_type(self.tx_type)
        if isinstance(self.tx_date, str):
            self.tx_date = parse_date_str(self.tx_date)
        self.amount = validate_amount(self.amount)
        self.category = normalize_category(self.category)
        self.memo = self.memo.strip()
        self.tags = parse_tags(self.tags)

    @property
    def month(self) -> str:
        """YYYY-MM 키 반환."""
        return self.tx_date.strftime("%Y-%m")

    @property
    def date_str(self) -> str:
        """YYYY-MM-DD 문자열 반환."""
        return self.tx_date.isoformat()

    @property
    def tags_csv(self) -> str:
        """CSV 내보내기용 쉼표 구분 문자열."""
        return ",".join(self.tags)

    def to_dict(self) -> dict[str, Any]:
        """JSONL 저장용 딕셔너리 변환."""
        return {
            "id": self.id,
            "type": self.tx_type,
            "date": self.date_str,
            "amount": self.amount,
            "category": self.category,
            "memo": self.memo,
            "tags": self.tags,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Transaction:
        """JSONL 딕셔너리에서 Transaction 복원."""
        try:
            tx_id = str(data["id"])
            tx_type = validate_tx_type(str(data["type"]))
            tx_date = parse_date_str(str(data["date"]))
            amount = validate_amount(data["amount"])
            category = normalize_category(str(data["category"]))
        except KeyError as exc:
            raise StorageError(
                f"거래 데이터 필수 필드가 누락되었습니다: {exc}",
                hint="transactions.jsonl 파일의 손상 여부를 확인하세요.",
            ) from exc

        memo = str(data.get("memo") or "")
        tags = parse_tags(data.get("tags"))
        return cls(
            id=tx_id,
            tx_type=tx_type,
            tx_date=tx_date,
            amount=amount,
            category=category,
            memo=memo,
            tags=tags,
        )

    def to_csv_row(self) -> dict[str, str]:
        """CSV export 최소 스키마에 맞춘 행 변환."""
        return {
            "date": self.date_str,
            "type": self.tx_type,
            "category": self.category,
            "amount": str(self.amount),
            "memo": self.memo,
            "tags": self.tags_csv,
        }


@dataclass(slots=True)
class BudgetRecord:
    """월별 예산 모델."""

    month: str
    amount: int

    def __post_init__(self) -> None:
        self.month = validate_month_str(self.month)
        self.amount = validate_amount(self.amount)

    def to_dict(self) -> dict[str, Any]:
        return {"month": self.month, "amount": self.amount}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BudgetRecord:
        try:
            return cls(month=str(data["month"]), amount=validate_amount(data["amount"]))
        except KeyError as exc:
            raise StorageError(
                f"예산 데이터 필수 필드가 누락되었습니다: {exc}",
                hint="budgets.jsonl 파일의 손상 여부를 확인하세요.",
            ) from exc


@dataclass(slots=True)
class SearchFilter:
    """스트리밍 검색 조건."""

    date_from: date | None = None
    date_to: date | None = None
    category: str | None = None
    tx_type: TxType | None = None
    query: str | None = None
    tag: str | None = None

    def __post_init__(self) -> None:
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValidationError(
                "검색 시작일(-from)이 종료일(-to)보다 늦을 수 없습니다.",
                hint="-from과 -to 날짜 순서를 확인하세요.",
            )
        if self.category is not None:
            self.category = self.category.strip() or None
        if self.tx_type is not None:
            self.tx_type = validate_tx_type(self.tx_type)
        if self.query is not None:
            self.query = self.query.strip().lower() or None
        if self.tag is not None:
            self.tag = self.tag.strip() or None

    def matches(self, tx: Transaction) -> bool:
        if self.date_from and tx.tx_date < self.date_from:
            return False
        if self.date_to and tx.tx_date > self.date_to:
            return False
        if self.category and tx.category != self.category:
            return False
        if self.tx_type and tx.tx_type != self.tx_type:
            return False
        if self.query and self.query not in tx.memo.lower():
            return False
        if self.tag and self.tag not in tx.tags:
            return False
        return True


@dataclass(slots=True)
class CategorySpend:
    """카테고리별 지출 집계 항목."""

    category: str
    amount: int


@dataclass(slots=True)
class SummaryReport:
    """월별 요약 리포트."""

    month: str
    count: int
    total_income: int
    total_expense: int
    top_expenses: list[CategorySpend]
    budget_amount: int | None = None

    @property
    def balance(self) -> int:
        return self.total_income - self.total_expense

    @property
    def budget_usage_rate(self) -> float | None:
        if not self.budget_amount:
            return None
        return (self.total_expense / self.budget_amount) * 100.0

    @property
    def is_over_budget(self) -> bool:
        if self.budget_amount is None:
            return False
        return self.total_expense > self.budget_amount
from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
import csv
from dataclasses import dataclass
from pathlib import Path

from .decorators import log_execution
from .models import (
    BudgetRecord,
    CategorySpend,
    ConflictError,
    NotFoundError,
    SearchFilter,
    StorageError,
    SummaryReport,
    Transaction,
    TxType,
    ValidationError,
    normalize_category,
    parse_date_str,
    parse_tags,
    validate_amount,
    validate_month_str,
    validate_tx_type,
)
from .repository import BudgetStore, CategoryStore, StoragePaths, TransactionRepository

CSV_COLUMNS: tuple[str, ...] = (
    "date",
    "type",
    "category",
    "amount",
    "memo",
    "tags",
)


@dataclass(slots=True)
class ImportResult:
    """CSV 가져오기 결과."""

    imported: int = 0
    skipped: int = 0
    errors: list[str] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.errors is None:
            self.errors = []


class BudgetService:
    """가계부 도메인 서비스 계층."""

    def __init__(
        self,
        paths: StoragePaths | None = None,
        tx_repo: TransactionRepository | None = None,
        category_store: CategoryStore | None = None,
        budget_store: BudgetStore | None = None,
    ) -> None:
        self.paths = paths or StoragePaths()
        self.tx_repo = tx_repo or TransactionRepository(self.paths)
        self.category_store = category_store or CategoryStore(self.paths)
        self.budget_store = budget_store or BudgetStore(self.paths)

    def init_storage(self) -> bool:
        """저장소 초기화 여부 반환."""
        return self.paths.ensure_initialized(seed_categories=True)

    # --- 거래 CRUD & 조회 ---

    @log_execution("create_transaction")
    def create_transaction(
        self,
        *,
        tx_date_str: str,
        tx_type_str: str,
        category_str: str,
        amount_raw: int | str,
        memo: str = "",
        tags_raw: str | list[str] | None = None,
    ) -> Transaction:
        """검증 및 카테고리 존재 확인 후 거래를 저장."""
        self.paths.ensure_initialized()
        tx_date = parse_date_str(tx_date_str)
        tx_type = validate_tx_type(tx_type_str)
        category = normalize_category(category_str)
        if not self.category_store.exists(category):
            raise ValidationError(
                f"등록되지 않은 카테고리입니다: {category}",
                hint="category add 명령으로 먼저 등록하거나 category list를 확인하세요.",
            )
        amount = validate_amount(amount_raw)
        tags = parse_tags(tags_raw)

        tx_id = self.tx_repo.next_id()
        tx = Transaction(
            id=tx_id,
            tx_type=tx_type,
            tx_date=tx_date,
            amount=amount,
            category=category,
            memo=memo,
            tags=tags,
        )
        return self.tx_repo.append(tx)

    def _iter_sorted_latest(self, stream: Iterator[Transaction]) -> list[Transaction]:
        """스트리밍된 거래를 최신순(날짜 내림차순, ID 내림차순)으로 정렬."""
        return sorted(
            stream,
            key=lambda tx: (tx.date_str, tx.id),
            reverse=True,
        )

    def list_transactions(self, *, limit: int = 20) -> list[Transaction]:
        """거래 목록을 스트리밍으로 읽고 최신순으로 limit건 반환."""
        if limit <= 0:
            raise ValidationError(
                "-limit 값은 1 이상의 정수여야 합니다.",
                hint="예: list -limit 10",
            )
        ordered = self._iter_sorted_latest(self.tx_repo.iter_transactions())
        return ordered[:limit]

    def search_transactions(
        self,
        search_filter: SearchFilter,
        *,
        limit: int | None = None,
    ) -> list[Transaction]:
        """조건에 맞는 거래를 제너레이터 스트리밍으로 필터링 후 최신순 반환."""
        if limit is not None and limit <= 0:
            raise ValidationError(
                "-limit 값은 1 이상의 정수여야 합니다.",
                hint="예: search -q 점심 -limit 20",
            )
        matched = (tx for tx in self.tx_repo.iter_transactions() if search_filter.matches(tx))
        ordered = self._iter_sorted_latest(matched)
        return ordered[:limit] if limit is not None else ordered

    def get_transaction(self, tx_id: str) -> Transaction:
        """ID로 단일 거래 조회."""
        target = tx_id.strip()
        for tx in self.tx_repo.iter_transactions():
            if tx.id == target:
                return tx
        raise NotFoundError(
            f"거래 ID를 찾을 수 없습니다: {target}",
            hint="list 또는 search 명령으로 유효한 거래 ID를 확인하세요.",
        )

    @log_execution("update_transaction")
    def update_transaction(
        self,
        tx_id: str,
        *,
        tx_date_str: str | None = None,
        tx_type_str: str | None = None,
        category_str: str | None = None,
        amount_raw: int | str | None = None,
        memo: str | None = None,
        tags_raw: str | list[str] | None = None,
    ) -> Transaction:
        """지정된 필드만 갱신하고 원자적으로 저장."""
        current = self.get_transaction(tx_id)

        new_date = parse_date_str(tx_date_str) if tx_date_str is not None else current.tx_date
        new_type = validate_tx_type(tx_type_str) if tx_type_str is not None else current.tx_type
        if category_str is not None:
            new_category = normalize_category(category_str)
            if not self.category_store.exists(new_category):
                raise ValidationError(
                    f"등록되지 않은 카테고리입니다: {new_category}",
                    hint="category add 명령으로 먼저 등록하세요.",
                )
        else:
            new_category = current.category

        new_amount = validate_amount(amount_raw) if amount_raw is not None else current.amount
        new_memo = memo.strip() if memo is not None else current.memo
        new_tags = parse_tags(tags_raw) if tags_raw is not None else list(current.tags)

        updated = Transaction(
            id=current.id,
            tx_type=new_type,
            tx_date=new_date,
            amount=new_amount,
            category=new_category,
            memo=new_memo,
            tags=new_tags,
        )
        return self.tx_repo.update(updated)

    @log_execution("delete_transaction")
    def delete_transaction(self, tx_id: str) -> Transaction:
        """ID로 거래 삭제."""
        return self.tx_repo.delete(tx_id)

    # --- 월별 요약 & 예산 ---

    @log_execution("set_budget")
    def set_budget(self, month: str, amount_raw: int | str) -> BudgetRecord:
        """월별 예산 저장."""
        validated_month = validate_month_str(month)
        amount = validate_amount(amount_raw)
        return self.budget_store.set_budget(validated_month, amount)

    def summarize_month(self, month: str, *, top_n: int = 3) -> SummaryReport:
        """해당 월의 총수입, 총지출, 잔액, 지출 TOP N, 예산 사용률 계산."""
        target_month = validate_month_str(month)
        if top_n <= 0:
            raise ValidationError(
                "-top 값은 1 이상의 정수여야 합니다.",
                hint="예: summary -month 2024-01 -top 3",
            )

        count = 0
        total_income = 0
        total_expense = 0
        expense_by_category: Counter[str] = Counter()

        for tx in self.tx_repo.iter_transactions():
            if tx.month != target_month:
                continue
            count += 1
            if tx.tx_type == "income":
                total_income += tx.amount
            else:
                total_expense += tx.amount
                expense_by_category[tx.category] += tx.amount

        top_expenses = [
            CategorySpend(category=cat, amount=amt)
            for cat, amt in expense_by_category.most_common(top_n)
        ]

        budget = self.budget_store.get(target_month)
        return SummaryReport(
            month=target_month,
            count=count,
            total_income=total_income,
            total_expense=total_expense,
            top_expenses=top_expenses,
            budget_amount=budget.amount if budget else None,
        )

    # --- 카테고리 관리 ---

    def list_categories(self) -> list[str]:
        return self.category_store.list_categories()

    def add_category(self, name: str) -> str:
        return self.category_store.add(name)

    def remove_category(
        self,
        name: str,
        *,
        replace_with: str | None = None,
    ) -> tuple[str, int]:
        """카테고리 삭제. 사용 중이면 replace_with로 치환하거나 ConflictError 발생."""
        target = normalize_category(name)
        usage_count = self.tx_repo.count_by_category(target)
        replaced_count = 0

        if usage_count > 0:
            if replace_with is None:
                raise ConflictError(
                    f"'{target}' 카테고리를 사용하는 거래가 {usage_count}건 있습니다.",
                    hint="대체 카테고리를 지정해 치환 후 삭제하거나 해당 거래를 먼저 수정하세요.",
                )
            replacement = normalize_category(replace_with)
            if replacement == target:
                raise ValidationError(
                    "대체 카테고리는 삭제 대상과 달라야 합니다.",
                    hint="다른 등록된 카테고리명을 입력하세요.",
                )
            if not self.category_store.exists(replacement):
                raise ValidationError(
                    f"대체 카테고리가 등록되어 있지 않습니다: {replacement}",
                    hint="category add로 먼저 등록하세요.",
                )
            replaced_count = self.tx_repo.replace_category(target, replacement)

        removed = self.category_store.remove(target)
        return removed, replaced_count

    # --- CSV Import / Export ---

    def export_csv(
        self,
        out_path: Path | str,
        *,
        month: str | None = None,
        date_from_str: str | None = None,
        date_to_str: str | None = None,
    ) -> tuple[Path, int]:
        """조건에 맞는 거래를 UTF-8 CSV(헤더 포함)로 내보낸다."""
        if not month and not (date_from_str or date_to_str):
            raise ValidationError(
                "export에는 -month 또는 -from/-to 조건 중 하나 이상이 필요합니다.",
                hint="예: export -out export.csv -month 2024-01",
            )

        if month is not None:
            target_month = validate_month_str(month)
            date_from = parse_date_str(f"{target_month}-01")
            # 다음 달 1일 직전일까지 계산
            year, mon = map(int, target_month.split("-"))
            if mon == 12:
                next_first = parse_date_str(f"{year + 1}-01-01")
            else:
                next_first = parse_date_str(f"{year}-{mon + 1:02d}-01")
            from datetime import timedelta

            date_to = next_first - timedelta(days=1)
        else:
            date_from = parse_date_str(date_from_str) if date_from_str else None
            date_to = parse_date_str(date_to_str) if date_to_str else None

        tx_type: TxType | None = None
        search_filter = SearchFilter(
            date_from=date_from,
            date_to=date_to,
            tx_type=tx_type,
        )
        rows = self.search_transactions(search_filter)
        # 내보내기는 날짜 오름차순으로 정렬하면 가독성이 좋음
        rows.sort(key=lambda tx: (tx.date_str, tx.id))

        target_path = Path(out_path)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with target_path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(CSV_COLUMNS))
                writer.writeheader()
                for tx in rows:
                    writer.writerow(tx.to_csv_row())
        except OSError as exc:
            raise StorageError(
                f"CSV 내보내기 실패: {exc.strerror or exc}",
                hint="출력 파일 경로(-out)와 쓰기 권한을 확인하세요.",
            ) from exc

        return target_path, len(rows)

    def import_csv(self, src_path: Path | str) -> ImportResult:
        """CSV 파일을 읽어 검증 후 거래를 일괄 등록한다."""
        self.paths.ensure_initialized()
        source = Path(src_path)
        if not source.exists():
            raise NotFoundError(
                f"가져올 CSV 파일을 찾을 수 없습니다: {source}",
                hint="-from 경로에 파일이 존재하는지 확인하세요.",
            )

        result = ImportResult()
        valid_transactions: list[Transaction] = []
        existing_categories = set(self.category_store.list_categories())

        try:
            with source.open("r", encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle)
                if reader.fieldnames is None:
                    raise ValidationError(
                        "CSV 헤더가 없습니다.",
                        hint="헤더: date,type,category,amount,memo,tags",
                    )
                missing_cols = [col for col in ("date", "type", "category", "amount") if col not in reader.fieldnames]
                if missing_cols:
                    raise ValidationError(
                        f"필수 CSV 컬럼이 누락되었습니다: {', '.join(missing_cols)}",
                        hint="헤더: date,type,category,amount,memo,tags",
                    )

                next_seq = 0
                for tx in self.tx_repo.iter_transactions():
                    from .models import parse_tx_id_seq

                    next_seq = max(next_seq, parse_tx_id_seq(tx.id))

                for row_no, row in enumerate(reader, start=2):
                    try:
                        tx_date = parse_date_str(str(row.get("date") or ""))
                        tx_type = validate_tx_type(str(row.get("type") or ""))
                        category = normalize_category(str(row.get("category") or ""))
                        if category not in existing_categories:
                            raise ValidationError(
                                f"미등록 카테고리({category})",
                                hint="category add로 먼저 등록하세요.",
                            )
                        amount = validate_amount(row.get("amount") if row.get("amount") is not None else "")
                        memo = str(row.get("memo") or "").strip()
                        tags = parse_tags(row.get("tags"))

                        next_seq += 1
                        from .models import format_tx_id

                        tx = Transaction(
                            id=format_tx_id(next_seq),
                            tx_type=tx_type,
                            tx_date=tx_date,
                            amount=amount,
                            category=category,
                            memo=memo,
                            tags=tags,
                        )
                        valid_transactions.append(tx)
                        result.imported += 1
                    except ValidationError as exc:
                        result.skipped += 1
                        result.errors.append(f"{row_no}행: {exc.message}")
        except OSError as exc:
            raise StorageError(
                f"CSV 파일을 읽을 수 없습니다: {exc.strerror or exc}",
                hint="파일 인코딩(UTF-8)과 읽기 권한을 확인하세요.",
            ) from exc

        if valid_transactions:
            self.tx_repo.append_many(valid_transactions)
        return result
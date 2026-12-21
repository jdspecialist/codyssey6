from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
import json
import os
from pathlib import Path
import tempfile

from .decorators import log_execution, measure_time
from .models import (
    BudgetRecord,
    NotFoundError,
    StorageError,
    Transaction,
    format_tx_id,
    normalize_category,
    parse_tx_id_seq,
)

DEFAULT_CATEGORIES: tuple[str, ...] = (
    "food",
    "transport",
    "rent",
    "salary",
    "etc",
)


class StoragePaths:
    """저장 디렉터리와 3개 영구 저장 파일 경로 관리."""

    def __init__(self, data_dir: Path | str = Path("data")) -> None:
        self.data_dir = Path(data_dir)
        self.transactions_file = self.data_dir / "transactions.jsonl"
        self.categories_file = self.data_dir / "categories.jsonl"
        self.budgets_file = self.data_dir / "budgets.jsonl"

    def ensure_initialized(self, *, seed_categories: bool = True) -> bool:
        """폴더와 3개 파일을 준비한다. 최초 생성 시 True 반환."""
        created = False
        try:
            if not self.data_dir.exists():
                self.data_dir.mkdir(parents=True, exist_ok=True)
                created = True

            for path in (
                self.transactions_file,
                self.categories_file,
                self.budgets_file,
            ):
                if not path.exists():
                    path.touch()
                    created = True

            if seed_categories and self.categories_file.stat().st_size == 0:
                lines = [
                    json.dumps({"name": name}, ensure_ascii=False)
                    for name in DEFAULT_CATEGORIES
                ]
                _atomic_write_lines(self.categories_file, lines)
        except OSError as exc:
            raise StorageError(
                f"저장소 초기화에 실패했습니다: {exc.strerror or exc}",
                hint="저장 디렉터리(-data-dir) 권한과 경로를 확인하세요.",
            ) from exc
        return created


def _atomic_write_lines(target_path: Path, lines: Iterable[str]) -> None:
    """임시 파일 작성 + fsync + os.replace로 원자적 파일 교체."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=target_path.parent,
            prefix=f".{target_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            for line in lines:
                tmp_file.write(line if line.endswith("\n") else f"{line}\n")
            tmp_file.flush()
            os.fsync(tmp_file.fileno())

        os.replace(tmp_path, target_path)
    except OSError as exc:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise StorageError(
            f"파일 저장 중 오류가 발생했습니다 ({target_path.name}): {exc.strerror or exc}",
            hint="디스크 공간과 파일 잠금 상태를 확인하세요.",
        ) from exc


def _iter_jsonl(path: Path) -> Iterator[tuple[int, dict[str, object]]]:
    """JSONL 파일을 줄 단위 스트리밍으로 읽는다."""
    if not path.exists():
        return
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line_no, raw_line in enumerate(handle, start=1):
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise StorageError(
                        f"{path.name} {line_no}번째 줄 JSON 파싱에 실패했습니다.",
                        hint="손상된 줄을 복구하거나 백업 파일로 되돌리세요.",
                    ) from exc
                if not isinstance(payload, dict):
                    raise StorageError(
                        f"{path.name} {line_no}번째 줄 형식이 객체(JSON object)가 아닙니다.",
                        hint="파일 내용을 확인하세요.",
                    )
                yield line_no, payload
    except OSError as exc:
        raise StorageError(
            f"{path.name} 파일을 읽을 수 없습니다: {exc.strerror or exc}",
            hint="파일 경로와 읽기 권한을 확인하세요.",
        ) from exc


class TransactionRepository:
    """거래 내역 영구 저장소 (스트리밍 읽기 + 원자적 수정/삭제)."""

    def __init__(self, paths: StoragePaths) -> None:
        self.paths = paths

    @measure_time("iter_transactions")
    def iter_transactions(self) -> Iterator[Transaction]:
        """파일 전체를 메모리에 올리지 않고 거래를 순차 yield한다."""
        for line_no, payload in _iter_jsonl(self.paths.transactions_file):
            try:
                yield Transaction.from_dict(payload)
            except StorageError as exc:
                raise StorageError(
                    f"{self.paths.transactions_file.name} {line_no}행 오류: {exc.message}",
                    hint=exc.hint,
                ) from exc

    def next_id(self) -> str:
        """기존 거래 ID 중 최대 순번을 스트리밍으로 찾아 다음 TX-xxxxxx ID를 발급."""
        max_seq = 0
        for tx in self.iter_transactions():
            seq = parse_tx_id_seq(tx.id)
            if seq > max_seq:
                max_seq = seq
        return format_tx_id(max_seq + 1)

    @log_execution("append_transaction")
    def append(self, tx: Transaction) -> Transaction:
        """새 거래 1건을 transactions.jsonl 끝에 추가."""
        self.paths.ensure_initialized()
        line = json.dumps(tx.to_dict(), ensure_ascii=False) + "\n"
        try:
            with self.paths.transactions_file.open("a", encoding="utf-8") as handle:
                handle.write(line)
                handle.flush()
                os.fsync(handle.fileno())
        except OSError as exc:
            raise StorageError(
                f"거래 추가 실패: {exc.strerror or exc}",
                hint="transactions.jsonl 쓰기 권한을 확인하세요.",
            ) from exc
        return tx

    @log_execution("append_transactions_many")
    def append_many(self, transactions: Sequence[Transaction]) -> int:
        """가져오기(import)용 다건 추가. 실제 기록된 건수 반환."""
        if not transactions:
            return 0
        self.paths.ensure_initialized()
        try:
            with self.paths.transactions_file.open("a", encoding="utf-8") as handle:
                for tx in transactions:
                    handle.write(json.dumps(tx.to_dict(), ensure_ascii=False) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
        except OSError as exc:
            raise StorageError(
                f"일괄 거래 저장 실패: {exc.strerror or exc}",
                hint="입력 CSV와 저장소 권한을 확인하세요.",
            ) from exc
        return len(transactions)

    @log_execution("update_transaction")
    def update(self, updated_tx: Transaction) -> Transaction:
        """특정 ID의 거래를 원자적 파일 교체로 갱신."""
        found = False
        new_lines: list[str] = []
        for tx in self.iter_transactions():
            if tx.id == updated_tx.id:
                found = True
                new_lines.append(json.dumps(updated_tx.to_dict(), ensure_ascii=False))
            else:
                new_lines.append(json.dumps(tx.to_dict(), ensure_ascii=False))

        if not found:
            raise NotFoundError(
                f"거래 ID를 찾을 수 없습니다: {updated_tx.id}",
                hint="list 또는 search 명령으로 유효한 거래 ID를 확인하세요.",
            )

        _atomic_write_lines(self.paths.transactions_file, new_lines)
        return updated_tx

    @log_execution("delete_transaction")
    def delete(self, tx_id: str) -> Transaction:
        """특정 ID의 거래를 삭제하고 원자적 파일 교체로 반영."""
        target_id = tx_id.strip()
        deleted: Transaction | None = None
        remaining_lines: list[str] = []

        for tx in self.iter_transactions():
            if tx.id == target_id:
                deleted = tx
            else:
                remaining_lines.append(json.dumps(tx.to_dict(), ensure_ascii=False))

        if deleted is None:
            raise NotFoundError(
                f"삭제할 거래 ID가 없습니다: {target_id}",
                hint="list 또는 search 명령으로 거래 ID를 확인하세요.",
            )

        _atomic_write_lines(self.paths.transactions_file, remaining_lines)
        return deleted

    def replace_category(self, old_category: str, new_category: str) -> int:
        """카테고리 삭제 시 대체 카테고리로 일괄 치환하고 변경 건수 반환."""
        old_name = normalize_category(old_category)
        new_name = normalize_category(new_category)
        replaced = 0
        new_lines: list[str] = []

        for tx in self.iter_transactions():
            if tx.category == old_name:
                tx.category = new_name
                replaced += 1
            new_lines.append(json.dumps(tx.to_dict(), ensure_ascii=False))

        if replaced > 0:
            _atomic_write_lines(self.paths.transactions_file, new_lines)
        return replaced

    def count_by_category(self, category: str) -> int:
        """특정 카테고리를 참조하는 거래 수를 스트리밍으로 집계."""
        target = normalize_category(category)
        return sum(1 for tx in self.iter_transactions() if tx.category == target)


class CategoryStore:
    """카테고리 목록 영구 저장소."""

    def __init__(self, paths: StoragePaths) -> None:
        self.paths = paths

    def list_categories(self) -> list[str]:
        """등록된 카테고리 목록을 정렬해 반환."""
        self.paths.ensure_initialized()
        categories: set[str] = set()
        for line_no, payload in _iter_jsonl(self.paths.categories_file):
            name = payload.get("name")
            if not isinstance(name, str) or not name.strip():
                raise StorageError(
                    f"{self.paths.categories_file.name} {line_no}행 카테고리 형식이 올바르지 않습니다.",
                    hint="categories.jsonl 파일을 확인하세요.",
                )
            categories.add(name.strip())
        return sorted(categories)

    def exists(self, category: str) -> bool:
        target = category.strip()
        return target in set(self.list_categories())

    def add(self, category: str) -> str:
        name = normalize_category(category)
        current = self.list_categories()
        if name not in current:
            current.append(name)
            lines = [
                json.dumps({"name": item}, ensure_ascii=False)
                for item in sorted(set(current))
            ]
            _atomic_write_lines(self.paths.categories_file, lines)
        return name

    def remove(self, category: str) -> str:
        name = normalize_category(category)
        current = self.list_categories()
        if name not in current:
            raise NotFoundError(
                f"등록되지 않은 카테고리입니다: {name}",
                hint="category list 명령으로 등록된 카테고리를 확인하세요.",
            )
        remaining = [item for item in current if item != name]
        lines = [
            json.dumps({"name": item}, ensure_ascii=False) for item in remaining
        ]
        _atomic_write_lines(self.paths.categories_file, lines)
        return name


class BudgetStore:
    """월별 예산 영구 저장소."""

    def __init__(self, paths: StoragePaths) -> None:
        self.paths = paths

    def _load_all(self) -> dict[str, BudgetRecord]:
        self.paths.ensure_initialized()
        records: dict[str, BudgetRecord] = {}
        for _, payload in _iter_jsonl(self.paths.budgets_file):
            record = BudgetRecord.from_dict(payload)
            records[record.month] = record
        return records

    def get(self, month: str) -> BudgetRecord | None:
        return self._load_all().get(month)

    def set_budget(self, month: str, amount: int) -> BudgetRecord:
        records = self._load_all()
        record = BudgetRecord(month=month, amount=amount)
        records[record.month] = record
        lines = [
            json.dumps(records[key].to_dict(), ensure_ascii=False)
            for key in sorted(records)
        ]
        _atomic_write_lines(self.paths.budgets_file, lines)
        return record
from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from .decorators import get_logger, handle_errors
from .models import SearchFilter, ValidationError, parse_date_str
from .repository import StoragePaths
from .service import BudgetService


def _prompt_validated(prompt_text: str, validator, *, allow_empty: bool = False):
    """검증 함수를 통과할 때까지 대화형으로 재입력받는다."""
    while True:
        raw = input(prompt_text).strip()
        if not raw and allow_empty:
            return ""
        try:
            return validator(raw)
        except ValidationError as exc:
            print(f"[오류] {exc.message}")
            if exc.hint:
                print(f"[힌트] {exc.hint}")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m budget_app",
        description="콘솔 기반 용돈 기입장(가계부) 프로그램",
        add_help=False,
    )
    parser.add_argument(
        "-h",
        "-help",
        "--help",
        action="help",
        help="도움말을 출력합니다.",
    )
    parser.add_argument(
        "-data-dir",
        "--data-dir",
        default="data",
        help="저장 폴더 경로 (기본값: ./data)",
    )
    parser.add_argument(
        "-verbose",
        "--verbose",
        action="store_true",
        help="stderr에 실행 로그 및 소요 시간을 출력합니다.",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    def add_sub(name: str, help_text: str) -> argparse.ArgumentParser:
        sub = subparsers.add_parser(name, help=help_text, add_help=False)
        sub.add_argument("-h", "-help", "--help", action="help", help="도움말을 출력합니다.")
        return sub

    # 1. add
    add_sub("add", "대화형으로 거래를 추가합니다.")

    # 2. list
    list_parser = add_sub("list", "최근 거래 목록을 조회합니다.")
    list_parser.add_argument("-limit", "--limit", type=int, default=20, help="출력할 최대 건수 (기본값: 20)")

    # 3. search
    search_parser = add_sub("search", "조건으로 거래를 검색합니다.")
    search_parser.add_argument("-from", "--from", dest="date_from", help="시작일 (YYYY-MM-DD)")
    search_parser.add_argument("-to", "--to", dest="date_to", help="종료일 (YYYY-MM-DD)")
    search_parser.add_argument("-category", "--category", help="카테고리명")
    search_parser.add_argument("-type", "--type", dest="tx_type", help="income 또는 expense")
    search_parser.add_argument("-q", "--q", dest="query", help="메모 키워드")
    search_parser.add_argument("-tag", "--tag", help="태그명")
    search_parser.add_argument("-limit", "--limit", type=int, default=None, help="최대 출력 건수")

    # 4. summary
    summary_parser = add_sub("summary", "월별 요약과 예산 사용률을 출력합니다.")
    summary_parser.add_argument("-month", "--month", required=True, help="대상 월 (YYYY-MM)")
    summary_parser.add_argument("-top", "--top", type=int, default=3, help="지출 TOP N (기본값: 3)")

    # 5. budget
    budget_parser = add_sub("budget", "월별 예산을 설정합니다.")
    budget_sub = budget_parser.add_subparsers(dest="budget_cmd", required=True)
    budget_set = budget_sub.add_parser("set", help="월 예산을 저장합니다.", add_help=False)
    budget_set.add_argument("-h", "-help", "--help", action="help", help="도움말을 출력합니다.")
    budget_set.add_argument("-month", "--month", required=True, help="대상 월 (YYYY-MM)")
    budget_set.add_argument("-amount", "--amount", required=True, help="예산 금액 (양수 정수)")

    # 6. category
    cat_parser = add_sub("category", "카테고리를 관리합니다.")
    cat_sub = cat_parser.add_subparsers(dest="category_cmd", required=True)

    cat_add = cat_sub.add_parser("add", help="카테고리를 추가합니다.", add_help=False)
    cat_add.add_argument("-h", "-help", "--help", action="help", help="도움말을 출력합니다.")
    cat_add.add_argument("name", nargs="?", help="카테고리명 (미입력 시 대화형)")

    cat_list = cat_sub.add_parser("list", help="카테고리 목록을 출력합니다.", add_help=False)
    cat_list.add_argument("-h", "-help", "--help", action="help", help="도움말을 출력합니다.")

    cat_remove = cat_sub.add_parser("remove", help="카테고리를 삭제합니다.", add_help=False)
    cat_remove.add_argument("-h", "-help", "--help", action="help", help="도움말을 출력합니다.")
    cat_remove.add_argument("name", help="삭제할 카테고리명")
    cat_remove.add_argument("-replace-with", "--replace-with", dest="replace_with", help="사용 중일 때 대체 카테고리명")

    # 7. update (옵션 기반 고정)
    update_parser = add_sub("update", "기존 거래를 수정합니다.")
    update_parser.add_argument("-id", "--id", dest="tx_id", required=True, help="거래 ID (예: TX-000001)")
    update_parser.add_argument("-date", "--date", dest="tx_date", help="날짜 (YYYY-MM-DD)")
    update_parser.add_argument("-type", "--type", dest="tx_type", help="income 또는 expense")
    update_parser.add_argument("-category", "--category", help="카테고리명")
    update_parser.add_argument("-amount", "--amount", help="금액 (양수 정수)")
    update_parser.add_argument("-memo", "--memo", help="메모")
    update_parser.add_argument("-tags", "--tags", help="쉼표 구분 태그")

    # 8. delete
    delete_parser = add_sub("delete", "기존 거래를 삭제합니다.")
    delete_parser.add_argument("-id", "--id", dest="tx_id", required=True, help="거래 ID (예: TX-000001)")

    # 9. import
    import_parser = add_sub("import", "CSV 파일에서 거래를 일괄 가져옵니다.")
    import_parser.add_argument("-from", "--from", dest="src_csv", required=True, help="입력 CSV 경로")

    # 10. export
    export_parser = add_sub("export", "조건에 맞는 거래를 CSV로 내보냅니다.")
    export_parser.add_argument("-out", "--out", dest="out_csv", required=True, help="출력 CSV 경로")
    export_parser.add_argument("-month", "--month", help="대상 월 (YYYY-MM)")
    export_parser.add_argument("-from", "--from", dest="date_from", help="시작일 (YYYY-MM-DD)")
    export_parser.add_argument("-to", "--to", dest="date_to", help="종료일 (YYYY-MM-DD)")

    return parser


def _print_transactions(transactions) -> None:
    if not transactions:
        print("조회된 거래가 없습니다.")
        return
    for tx in transactions:
        tags_part = f" [{', '.join(tx.tags)}]" if tx.tags else ""
        print(
            f"{tx.id} | {tx.date_str} | {tx.tx_type:<7} | "
            f"{tx.category:<10} | {tx.amount:>8} | {tx.memo}{tags_part}"
        )


def _dispatch(args: argparse.Namespace, service: BudgetService) -> int:
    cmd = args.command

    if cmd == "add":
        service.init_storage()
        available = service.list_categories()
        print(f"등록된 카테고리: {', '.join(available)}")

        tx_date_str = _prompt_validated(
            "날짜(YYYY-MM-DD): ",
            lambda v: parse_date_str(v).isoformat(),
        )
        tx_type_str = _prompt_validated(
            "타입(income/expense): ",
            lambda v: __import__("budget_app.models", fromlist=["validate_tx_type"]).validate_tx_type(v),
        )

        def _validate_category(v: str) -> str:
            from .models import normalize_category

            cat = normalize_category(v)
            if not service.category_store.exists(cat):
                raise ValidationError(
                    f"등록되지 않은 카테고리입니다: {cat}",
                    hint=f"사용 가능 카테고리: {', '.join(service.list_categories())}",
                )
            return cat

        category_str = _prompt_validated("카테고리: ", _validate_category)
        amount_raw = _prompt_validated(
            "금액(양수): ",
            lambda v: __import__("budget_app.models", fromlist=["validate_amount"]).validate_amount(v),
        )
        memo = input("메모(선택): ").strip()
        tags_raw = input("태그(쉼표로 구분, 없으면 엔터): ").strip()

        created = service.create_transaction(
            tx_date_str=tx_date_str,
            tx_type_str=tx_type_str,
            category_str=category_str,
            amount_raw=amount_raw,
            memo=memo,
            tags_raw=tags_raw,
        )
        print(f"[저장 완료] id={created.id}")
        return 0

    if cmd == "list":
        rows = service.list_transactions(limit=args.limit)
        _print_transactions(rows)
        return 0

    if cmd == "search":
        search_filter = SearchFilter(
            date_from=parse_date_str(args.date_from) if args.date_from else None,
            date_to=parse_date_str(args.date_to) if args.date_to else None,
            category=args.category,
            tx_type=args.tx_type,
            query=args.query,
            tag=args.tag,
        )
        rows = service.search_transactions(search_filter, limit=args.limit)
        _print_transactions(rows)
        return 0

    if cmd == "summary":
        report = service.summarize_month(args.month, top_n=args.top)
        if report.count == 0:
            print(f"{report.month} 데이터 없음")
        else:
            print(f"총 수입: {report.total_income}원")
            print(f"총 지출: {report.total_expense}원")
            print(f"잔액: {report.balance}원")

        if report.budget_amount is not None and report.budget_usage_rate is not None:
            print(
                f"예산: {report.budget_amount}원 "
                f"(사용률 {report.budget_usage_rate:.1f}%)"
            )
            if report.is_over_budget:
                over = report.total_expense - report.budget_amount
                print(f"[경고] 월 예산을 {over}원 초과했습니다.")

        if report.top_expenses:
            print(f"\n지출 TOP {len(report.top_expenses)}")
            for idx, item in enumerate(report.top_expenses, start=1):
                print(f"{idx}) {item.category} {item.amount}원")
        return 0

    if cmd == "budget" and args.budget_cmd == "set":
        record = service.set_budget(args.month, args.amount)
        print(f"[저장 완료] {record.month} 예산 {record.amount}원")
        return 0

    if cmd == "category":
        if args.category_cmd == "add":
            name = args.name if args.name else input("카테고리명: ").strip()
            saved = service.add_category(name)
            print(f"[저장 완료] category={saved}")
            return 0
        if args.category_cmd == "list":
            for cat in service.list_categories():
                print(cat)
            return 0
        if args.category_cmd == "remove":
            removed, replaced = service.remove_category(
                args.name,
                replace_with=args.replace_with,
            )
            if replaced > 0:
                print(f"[삭제 완료] category={removed} (거래 {replaced}건 대체 카테고리 반영)")
            else:
                print(f"[삭제 완료] category={removed}")
            return 0

    if cmd == "update":
        updated = service.update_transaction(
            args.tx_id,
            tx_date_str=args.tx_date,
            tx_type_str=args.tx_type,
            category_str=args.category,
            amount_raw=args.amount,
            memo=args.memo,
            tags_raw=args.tags,
        )
        print(f"[수정 완료] id={updated.id}")
        return 0

    if cmd == "delete":
        deleted = service.delete_transaction(args.tx_id)
        print(f"[삭제 완료] id={deleted.id}")
        return 0

    if cmd == "import":
        result = service.import_csv(args.src_csv)
        print(f"[완료] imported={result.imported}, skipped={result.skipped}")
        for err in result.errors[:10]:
            print(f"  - {err}")
        return 0

    if cmd == "export":
        out_path, count = service.export_csv(
            args.out_csv,
            month=args.month,
            date_from_str=args.date_from,
            date_to_str=args.date_to,
        )
        print(f"[완료] {out_path} ({count} records)")
        return 0

    raise ValidationError(f"알 수 없는 명령입니다: {cmd}")


@handle_errors()
def run_cli(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    get_logger(verbose=args.verbose)

    paths = StoragePaths(Path(args.data_dir))
    service = BudgetService(paths=paths)
    return _dispatch(args, service)
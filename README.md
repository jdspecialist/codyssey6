<<<<<<< HEAD
# codyssey6
나만의 용돈 기입장 프로그램 만들기
=======
# 나만의 용돈 기입장 (budget_app)

Python 3.10+ 표준 라이브러리만으로 구현한 콘솔 기반 가계부 프로그램입니다. 제너레이터 스트리밍, 데코레이터 기반 공통 관심사 분리, 타입 힌트, 원자적 파일 교체를 적용했습니다.

## 설계 결정 사항 (고정 옵션)
- **저장 포맷:** JSONL (`transactions.jsonl`, `categories.jsonl`, `budgets.jsonl`)
- **초기 카테고리 정책:** `(안 A)` 기본 카테고리 자동 생성 (`food`, `transport`, `rent`, `salary`, `etc`)
- **거래 수정(`update`) 방식:** `(안 A)` 옵션 기반 (`-id` 및 수정할 필드 옵션 지정)
- **CLI 옵션 표기:** 리눅스 표준 단일 하이픈(`-`) 기준 (`--` 별칭도 일부 호환)

## 프로젝트 구조
```text
budget_project/
├── budget_app/
│   ├── __init__.py
│   ├── __main__.py        # 진입점 (exit code 처리)
│   ├── cli.py             # argparse 파싱, 대화형 입력, 출력 포맷팅
│   ├── models.py          # dataclass 모델, 검증 로직, 커스텀 예외
│   ├── decorators.py      # 예외 처리, 로그, 실행 시간 측정 데코레이터
│   ├── repository.py      # JSONL 스트리밍 읽기, 원자적 파일 교체
│   └── service.py         # CRUD, 검색, 요약, 예산 경고, CSV import/export
├── data/                  # 기본 저장 폴더 (-data-dir로 변경 가능)
│   ├── transactions.jsonl
│   ├── categories.jsonl
│   └── budgets.jsonl
└── README.md
>>>>>>> ed1c742 (feat: add CLI budget_app with streaming, decorators, and atomic storage)

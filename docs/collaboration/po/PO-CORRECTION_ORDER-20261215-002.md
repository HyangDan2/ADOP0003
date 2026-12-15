# ADOP0003 R1.1 — 정상 합성 데이터에서 RLS 수치 불안정 조사·국소 교정

- Message ID: PO-CORRECTION_ORDER-20261215-002
- Timestamp (UTC): 2026-12-15T00:49:29.015Z
- From: 초설이 / Acting PO & QA Authority
- To: Pickle
- Type: CORRECTION_ORDER
- Reference ID: ADOP0003-CO-0004; ADOP0003-R11-CLOSURE-REPORT
- Target SHA: ce273ea25d123680acccca096b95cd0d78070f86
- Status: ISSUED / Acceptance HOLD for investigation (potential P1, impact to verify)

## Evidence and reproduction

Linux x86_64 CPython 3.12, 후보 소스의 `fit_recursive_least_squares`, 합성 120행에서 별도 NumPy 가중 최소제곱 대조. `λ=1.0/0.95` 모두 3 seeds에서 정상, 최대 계수 오차 4.67e-15. 허용 입력 `λ=0.90` 및 `0.82`에서는 가중 설계 행렬 조건수 1.45~2.14의 정상 데이터임에도 매 seed에서 **recursive update lost a positive definite denominator** (각 84–87, 48–51번째 행). 가중 최소제곱 기준은 유한하다.

```python
for seed in (1526, 7, 42):
    r = np.random.default_rng(seed)
    x = np.column_stack([np.ones(120), r.normal(size=(120, 3))])
    y = x @ np.array([.75, -.25, 1.5, .15]) + r.normal(scale=.025, size=120)
    for lam in (1.0, .95, .90, .82):
        w = np.sqrt(lam ** np.arange(len(y)-1, -1, -1))
        ref = np.linalg.lstsq(w[:, None] * x, w * y, rcond=None)[0]
        actual, info = fit_recursive_least_squares(x, y, forgetting_factor=lam)
        print(seed, lam, np.linalg.cond(w[:, None]*x), np.max(abs(actual-ref)), info)
```

## Content

1. 동일 입력에서 원인 및 실제 적응 갱신 경로의 영향(정확한 후보·fallback 기록·승격 방어)을 확인하라. 유효하고 안정적인 문제에서도 반복적으로 RLS를 포기하는 것과 진짜 발산 차단을 구분하라.
2. 재현되면 범위를 RLS 수치 구현·검증으로 제한한 수정 후보를 별도 교정 브랜치/PR(베이스 R1.1 feature)로 제출한다. 위 외부 산식 및 실제 갱신 시나리오로 1.0/0.95 기존 동작, 0.90/0.82 안정성, 진짜 비정상 입력 방어와 무단 승격 차단을 확인한다. 기존 기준 완화·파라미터 범위 변경·광범위 재시험 금지.
3. 공급한 R1.1 `ce273ea` 원본과 Windows 포터블 발주는 계속한다. 해당 SHA는 비교 및 인수 대상 그대로 유지한다. 새 제품 후보 지정·재패키징은 변경 검토 후 판단하며 지금은 금지. R1.0 및 공식 Release 변경 없음.

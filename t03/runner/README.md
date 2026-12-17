# runner/ — 담당: 유흠

실험 러너(Python): k6 시작 → T0+60s 장애 주입 → 중단 조건 감시 → 장애 해제 → Prometheus(`http://localhost:30090`)로 MTTR 계산 → `results/`에 리포트.
지표 정의·PromQL은 `../팀_인터페이스_규약.md` 6절. 리포트에 `shop/t03-deploy-info` ConfigMap 내용을 함께 기록.

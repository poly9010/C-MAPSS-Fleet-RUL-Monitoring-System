"""NASA 공식 test 셋(test_FD001 + RUL_FD001) 최종 평가. 1회용.

test 셋 구조
- 엔진 100대, 고장 전에 중간에서 잘린 기록. 정답은 '마지막 사이클의 실제 RUL' 하나뿐.
- 그래서 어느 사이클이든 실제 RUL = 마지막 RUL + (마지막 사이클 - 현재 사이클) 로 거꾸로 계산할 수 있음.

평가 방법 (결과 보기 전에 정함 = 사전 등록)
1) 예측 성능 : 엔진마다 마지막 사이클 1개만 채점 (표준 방식)
   - A. 100대 전체, 실제 RUL 그대로       → 다른 연구와 비교용
   - B. 실제 RUL <= 115 인 엔진만 (82대)  → 우리 CV·hold-out과 같은 기준
   - 베이스라인 : 학습 데이터(dev) 라벨 평균으로 모두 예측. 같은 방식으로 채점
2) 알람 : 실시간과 똑같이 사이클 순서대로 판단 (워밍업 제외 + 래칭, src/judge.py)
   - 알람이 울린 엔진 → 그 시점의 실제 RUL(리드타임)을 계산할 수 있음
   - 놓침 = 리드타임 < L 이거나, 알람 없이 이미 실제 RUL < L 인 엔진
   - 판정 불가 = 아직 알람이 없고 실제 RUL >= L (기록이 잘려서 앞으로 어떻게 될지 모름)
3) 품질검사 : 학습에 없던 데이터에서 정상 행을 잘못 거르는지 (오경보)

예측은 품질검사와 상관없이 모든 행으로 함 (hold-out 평가와 같은 조건).
저장된 최종 모델을 그대로 씀. 재학습·튜닝 없음.
결과 파일이 이미 있으면 실행을 멈춤. 꼭 다시 돌려야 할 때만 --force (2회차로 기록됨).

실행: 프로젝트 루트에서  python -m src.evaluate_test
"""
import json
import sys
from collections import deque
from datetime import datetime

import joblib
import numpy as np
import pandas as pd

from src.config import (ROOT, DATA_PROCESSED, SPLIT_PATH, MODEL_PATH, SENSORS, WINDOW_N,
                        RUL_CAP, ALARM_L, ALARM_T)
from src.evaluate import evaluate, phm_score, cap_rul
from src.features import make_features, feature_columns
from src.judge import update_alarm
from src.quality import load_json, check_row, update_qc_status

RAW_DIR = ROOT / "data" / "raw"
OUT_DIR = ROOT / "reports" / "test"
RESULT_PATH = OUT_DIR / "test_result.json"
PRED_PATH = OUT_DIR / "test_pred_last.csv"
LOG_PATH = OUT_DIR / "test_runs.log"

RAW_COLS = ["engine_id", "cycle", "op1", "op2", "op3"] + [f"s{i}" for i in range(1, 22)]


def load_test():
    """raw 파일을 읽어서 학습 때와 같은 열(engine_id, cycle, 사용 센서 12개)만 남김."""
    te = pd.read_csv(RAW_DIR / "test_FD001.txt", sep=r"\s+", header=None, names=RAW_COLS)
    te = te[["engine_id", "cycle"] + SENSORS]
    rul_end = pd.read_csv(RAW_DIR / "RUL_FD001.txt", header=None, names=["rul_end"])
    rul_end["engine_id"] = np.arange(1, len(rul_end) + 1)   # RUL 파일은 엔진 1번부터 순서대로 한 줄씩

    # 사이클마다 실제 RUL 계산 : 마지막 RUL + (마지막 사이클 - 현재 사이클)
    te = te.merge(rul_end, on="engine_id")
    last = te.groupby("engine_id")["cycle"].transform("max")
    te["RUL"] = te["rul_end"] + (last - te["cycle"])
    return te.drop(columns="rul_end")


def score(y_true, y_pred):
    """마지막 사이클 채점. RMSE, PHM(합·평균), 늦은 예측 비율."""
    y_true, y_pred = np.asarray(y_true, float), np.asarray(y_pred, float)
    return {"n": int(len(y_true)),
            "rmse": float(np.sqrt(np.mean((y_pred - y_true) ** 2))),
            "phm_sum": float(phm_score(y_true, y_pred)),
            "phm_mean": float(phm_score(y_true, y_pred) / len(y_true)),
            "late_ratio": float(np.mean(y_pred > y_true))}


def alarm_check(feats):
    """실시간과 같은 순서로 엔진마다 알람을 판단하고, 첫 알람 시점의 리드타임을 계산."""
    rows = []
    for eid, g in feats.sort_values(["engine_id", "cycle"]).groupby("engine_id"):
        stage, first_cycle, first_lead = 0, None, None
        for cyc, pred, rul in zip(g["cycle"], g["pred"], g["RUL"]):
            buffer_len = min(cyc, WINDOW_N)              # 품질검사 실패가 없으면 버퍼 길이 = min(사이클, N)
            new = update_alarm(stage, pred, buffer_len)  # 워밍업 제외 + 래칭 (화면과 같은 함수)
            if new > 0 and stage == 0:                   # 처음 알람이 울린 순간
                first_cycle, first_lead = int(cyc), float(rul)
            stage = new
        end_rul = float(g["RUL"].iloc[-1])

        if first_lead is not None:
            status = "놓침" if first_lead < ALARM_L else "제때"
        else:
            status = "놓침" if end_rul < ALARM_L else "판정 불가"
        rows.append({"engine_id": int(eid), "end_rul": end_rul, "end_stage": stage,
                     "first_alarm_cycle": first_cycle, "lead": first_lead, "status": status})
    return pd.DataFrame(rows)


def qc_check(te, qc_stats):
    """실시간과 같은 방식으로 품질검사를 돌려서, 걸린 행 수와 사유를 셈."""
    n_fail, reasons, escalated = 0, {}, set()
    for eid, g in te.sort_values(["engine_id", "cycle"]).groupby("engine_id"):
        buffer, last_cycle, streak = deque(maxlen=WINDOW_N), None, 0
        for _, row in g.iterrows():
            fails = check_row(row, last_cycle, buffer, qc_stats)
            streak, status = update_qc_status(fails, streak)
            last_cycle = row["cycle"]
            if status == "정상":
                buffer.append(row)
            if fails:
                n_fail += 1
                for f in fails:
                    reasons[f] = reasons.get(f, 0) + 1
            if status == "센서 점검 필요":
                escalated.add(int(eid))
    return {"n_rows": int(len(te)), "n_fail_rows": n_fail,
            "fail_ratio": n_fail / len(te), "reasons": reasons,
            "escalated_engines": sorted(escalated)}


def main(force=False):
    if RESULT_PATH.exists() and not force:
        print(f"이미 평가 결과가 있습니다: {RESULT_PATH.relative_to(ROOT)}")
        print("다시 평가하면 test 사용 횟수가 늘어납니다. 꼭 필요할 때만 --force")
        return
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    n_run = (len(LOG_PATH.read_text().splitlines()) if LOG_PATH.exists() else 0) + 1

    model = joblib.load(MODEL_PATH)
    meta = json.loads((ROOT / "models" / "rul_model_meta.json").read_text(encoding="utf-8"))
    assert meta["window_n"] == WINDOW_N and meta["feature_columns"] == feature_columns(), \
        "저장된 모델과 지금 config(N, 특징 열)가 다름 → 재학습 필요"

    te = load_test()

    # 1) 예측 : 학습·실시간과 같은 make_features, 모든 사이클 예측 (알람 판단에 필요)
    feats = make_features(te).merge(te[["engine_id", "cycle", "RUL"]], on=["engine_id", "cycle"])
    feats["pred"] = model.predict(feats[feature_columns()])
    last = feats.sort_values("cycle").groupby("engine_id").tail(1).sort_values("engine_id")

    # 베이스라인 : 학습 데이터(dev) 라벨 평균. test 정보는 쓰지 않음
    train = pd.read_csv(DATA_PROCESSED, index_col=0)
    split = pd.read_csv(SPLIT_PATH)
    dev_ids = split.loc[split["role"] == "dev", "engine_id"]
    base_value = float(cap_rul(train.loc[train["engine_id"].isin(dev_ids), "RUL"], RUL_CAP).mean())
    base = np.full(len(last), base_value)

    le115 = last["RUL"] <= RUL_CAP
    perf = {
        "A_all_100": score(last["RUL"], last["pred"]),
        "B_rul_le_115": score(last.loc[le115, "RUL"], last.loc[le115, "pred"]),
        "baseline_value": base_value,
        "baseline_A": score(last["RUL"], base),
        "baseline_B": score(last.loc[le115, "RUL"], base[le115.to_numpy()]),
    }
    # 실제 RUL 구간별 (어디서 잘 맞고 어디서 틀리는지)
    bins = pd.cut(last["RUL"], [0, 20, 40, 80, RUL_CAP, np.inf])
    err = last["pred"] - last["RUL"]
    by_bin = (err.groupby(bins, observed=True)
                 .agg(n="count", bias="mean", rmse=lambda e: float(np.sqrt(np.mean(e ** 2))))
                 .reset_index().rename(columns={"RUL": "true_rul"}))
    by_bin["true_rul"] = by_bin["true_rul"].astype(str)

    # 2) 알람
    eng = alarm_check(feats)
    ok = eng[eng["status"] == "제때"]
    alarm = {
        "T": ALARM_T, "L": ALARM_L,
        "status_counts": eng["status"].value_counts().to_dict(),
        "missed_ids": eng.loc[eng["status"] == "놓침", "engine_id"].tolist(),
        "lead_min": float(ok["lead"].min()) if len(ok) else None,
        "lead_median": float(ok["lead"].median()) if len(ok) else None,
        "mean_wasted_life": float((ok["lead"] - ALARM_L).mean()) if len(ok) else None,
        "end_stage_counts": eng["end_stage"].value_counts().sort_index().to_dict(),
    }

    # 3) 품질검사
    qc = qc_check(te, load_json())

    result = {"evaluated_at": datetime.now().isoformat(timespec="seconds"), "run_no": n_run,
              "model_trained_at": meta["trained_at"], "performance": perf,
              "by_true_rul": by_bin.to_dict(orient="records"), "alarm": alarm, "qc": qc}
    RESULT_PATH.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    last.merge(eng, on="engine_id")[["engine_id", "cycle", "RUL", "pred", "end_stage",
                                      "first_alarm_cycle", "lead", "status"]].to_csv(PRED_PATH, index=False)
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(f"{result['evaluated_at']} run {n_run}\n")

    # 출력
    print(f"[공식 test {n_run}회차] 엔진 100대, 마지막 사이클 채점")
    for k, bk, name in [("A_all_100", "baseline_A", "A. 100대 전체"),
                        ("B_rul_le_115", "baseline_B", "B. 실제 RUL<=115")]:
        m, b = perf[k], perf[bk]
        print(f"{name} ({m['n']}대): RMSE {m['rmse']:.2f} | PHM 합 {m['phm_sum']:.1f}, 평균 {m['phm_mean']:.2f}"
              f" | 늦은 예측 {m['late_ratio']:.0%}  (베이스라인 RMSE {b['rmse']:.2f})")
    print(by_bin.round(2).to_string(index=False))
    print(f"알람 T={ALARM_T}, L={ALARM_L}: {alarm['status_counts']} | 놓침 {alarm['missed_ids']}"
          f" | 리드타임 최소 {alarm['lead_min']} / 중앙값 {alarm['lead_median']}")
    print(f"품질검사: {qc['n_fail_rows']}/{qc['n_rows']}행 걸림 ({qc['fail_ratio']:.2%}) {qc['reasons']}"
          f" | 센서 점검 필요 엔진 {qc['escalated_engines']}")
    print(f"저장: {RESULT_PATH.relative_to(ROOT)}, {PRED_PATH.relative_to(ROOT)}")


if __name__ == "__main__":
    main(force="--force" in sys.argv)

# 발행자 (재생기 = 장비). 화면 없이 재생만 한다.
# 실행: 프로젝트 루트에서  PYTHONPATH=. python app/publisher.py
import json
import time
import pandas as pd
import paho.mqtt.client as mqtt

from src.config import DATA_PROCESSED, SPLIT_PATH, TICK_SEC

TOPIC_SENSOR = 'fleet/FD001/engine/{eid}/sensors'
TOPIC_STATUS = 'fleet/FD001/engine/{eid}/status'

# 장비가 실제로 보낼 수 있는 값만 고름 (RUL=정답, role·fold=분할 정보 → 보내지 않음)
# s9·s14는 모델에 안 쓰지만 수집·표시용으로 보냄 (W02 결정)
SEND_COLS = ['engine_id', 'cycle', 'op1', 'op2', 'op3',
             's2', 's3', 's4', 's7', 's8', 's9', 's11', 's12',
             's13', 's14', 's15', 's17', 's20', 's21']

# 데이터 불러오기 : merge 대신 replay 엔진 id로 거르기 → role·fold 열이 아예 안 붙음
train = pd.read_csv(DATA_PROCESSED, index_col=0)
split = pd.read_csv(SPLIT_PATH)
replay_ids = split.loc[split['role'] == 'replay', 'engine_id']
stream_20 = train[train['engine_id'].isin(replay_ids)]

missing = set(SEND_COLS) - set(stream_20.columns)   # 열 이름이 틀리면 시작 전에 멈춤
assert not missing, f'데이터에 없는 열: {missing}'

engine_cols = sorted(stream_20['engine_id'].unique().tolist())
replay_data = {eid: stream_20[stream_20['engine_id'] == eid]
                    .sort_values('cycle').reset_index(drop=True)
               for eid in engine_cols}

cursor = {eid: 0 for eid in engine_cols}        # 다음에 보낼 행 위치
finished = {eid: False for eid in engine_cols}  # 엔진별 종료 여부


def to_payload(row,ts):
    """한 행 → JSON 문자열. id·사이클은 int, 센서는 float, 결측은 null"""
    msg = {'engine_id': int(row['engine_id']), 'cycle': int(row['cycle']),'ts':ts}
    for c in SEND_COLS[2:]:
        v = row[c]
        msg[c] = None if pd.isna(v) else float(v)
    return json.dumps(msg)


client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id='replayer-01')
client.connect('localhost', port=1883, keepalive=60)
client.loop_start()   # 실제 전송은 백그라운드 스레드가 함

last_info = None      # 마지막 발행의 전송 상태 (끝낼 때 도착 확인용)
tick = 0

#  카운트를 직접 세지 않고 finished로 판단 → 일찍 멈추거나 무한 루프 도는 문제 해결
while not all(finished.values()):
    tick += 1
    ts = int(time.time()*1000)
    for eid in engine_cols:
        if finished[eid]:
            continue

        row = replay_data[eid].iloc[cursor[eid]]
        last_info = client.publish(TOPIC_SENSOR.format(eid=eid), to_payload(row,ts), qos=1)

        if cursor[eid] == len(replay_data[eid]) - 1:   # 마지막 행이면
            finished[eid] = True
            # 종료 메시지 : 처리기는 이걸로 수명(=고장 사이클)을 앎
            end = json.dumps({'engine_id': int(eid), 'event': 'end',
                              'last_cycle': int(row['cycle']),'ts':ts})
            last_info = client.publish(TOPIC_STATUS.format(eid=eid), end, qos=1)
            print(f'[tick {tick}] 엔진 {eid} 종료 (마지막 사이클 {int(row["cycle"])})')  # 한 번만 출력
        else:
            cursor[eid] += 1

    time.sleep(TICK_SEC)   # [고침 2] for 밖으로 → 한 틱(0.5초)에 20대가 1사이클씩

# 마지막 메시지가 브로커에 도착할 때까지 기다린 뒤 종료
if last_info is not None:
    last_info.wait_for_publish()
client.loop_stop()
client.disconnect()
print(f'재생 끝 : {tick}틱')